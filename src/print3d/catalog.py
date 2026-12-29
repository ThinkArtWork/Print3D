"""Rebuildable SQLite index over workspace asset manifests.

`assets/<id>/asset.json` stays the source of truth; `<workspace>/catalog.db` is a
disposable index (`entity`, `entity_fts`, append-only `provenance`, `relation`).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import InvalidArgument
from .filelock import exclusive
from .workspace import Workspace

_MANIFEST = "asset.json"  # same as assets.MANIFEST; local literal avoids an assets<->catalog import cycle

SCHEMA = """
CREATE TABLE IF NOT EXISTS entity (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT '', path TEXT NOT NULL DEFAULT '',
  sha256 TEXT, bytes INTEGER, tags TEXT NOT NULL DEFAULT '[]', meta TEXT NOT NULL DEFAULT '{}'
);
CREATE VIRTUAL TABLE IF NOT EXISTS entity_fts USING fts5(
  id, name, prompt, tags, tokenize='trigram');
CREATE TABLE IF NOT EXISTS provenance (
  id INTEGER PRIMARY KEY AUTOINCREMENT, entity_id TEXT NOT NULL,
  source_tool TEXT NOT NULL DEFAULT '', job_id TEXT, prompt TEXT NOT NULL DEFAULT '',
  provider TEXT, model TEXT, session_label TEXT, recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relation (
  from_id TEXT NOT NULL, to_id TEXT NOT NULL, kind TEXT NOT NULL,
  PRIMARY KEY (from_id, to_id, kind)
);
CREATE INDEX IF NOT EXISTS idx_entity_type_status ON entity(type, status);
CREATE INDEX IF NOT EXISTS idx_entity_type_updated ON entity(type, updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_provenance_entity ON provenance(entity_id);
"""

_UPSERT = """
INSERT INTO entity(id, type, name, status, created_at, updated_at, path, sha256, bytes, tags, meta)
VALUES(?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(id) DO UPDATE SET
  type=excluded.type, name=excluded.name, status=excluded.status,
  created_at=excluded.created_at, updated_at=excluded.updated_at,
  path=excluded.path, sha256=excluded.sha256, bytes=excluded.bytes,
  tags=excluded.tags, meta=excluded.meta
RETURNING rowid
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _safe_id(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value not in {".", ".."} and Path(value).name == value and "\\" not in value


def _valid_manifest(manifest: Any, directory_name: str) -> bool:
    """Reject manifests that would fail indexing or point at another asset's directory."""
    if not isinstance(manifest, dict) or not _safe_id(manifest.get("asset_id")):
        return False
    if manifest["asset_id"] != directory_name:
        return False
    if any(key in manifest and not isinstance(manifest[key], str) for key in ("name", "status", "created_at", "updated_at")):
        return False
    revisions = manifest.get("revisions", [])
    if not isinstance(revisions, list) or any(
        not isinstance(row, dict) or ("prompt" in row and not isinstance(row["prompt"], str))
        for row in revisions
    ):
        return False
    tags = manifest.get("tags", [])
    return isinstance(tags, list) and all(isinstance(tag, str) for tag in tags)


def _entity_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["tags"], data["meta"] = json.loads(data["tags"]), json.loads(data["meta"])
    return data


class Catalog:
    """Thread-safe SQLite index over workspace assets."""

    def __init__(self, workspace: Workspace, path: Path | None = None) -> None:
        self.workspace = workspace
        self.path = Path(path) if path is not None else workspace.root / "catalog.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # A rebuild holds the write transaction across its disk scan; let
        # concurrent writers wait for it instead of failing after 5 seconds.
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()

    def _init_schema(self) -> None:
        """Run DDL once per DB (v2 adds FTS id + updated index), not on every MCP call."""
        with exclusive(self.path), self._lock:
            if self._conn.execute("PRAGMA user_version").fetchone()[0] >= 2:
                return
            fts_cols = [r[1] for r in self._conn.execute("PRAGMA table_info(entity_fts)")]
            stale_fts = bool(fts_cols) and "id" not in fts_cols
            if stale_fts:
                self._conn.execute("DROP TABLE entity_fts")
            self._conn.executescript(SCHEMA)
            if self._conn.in_transaction:
                self._conn.commit()
            # Always rebuild on migration: an earlier attempt may have died after
            # the DDL but before the rebuild. Only mark v2 after it succeeds.
            self.rebuild()
            self._conn.execute("PRAGMA user_version=2")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Catalog:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def connection(self) -> sqlite3.Connection:
        """Raw read access (callers must hold ``_lock`` across concurrent reads)."""
        return self._conn

    def rebuild(self) -> dict[str, int]:
        """Atomically re-index manifests from disk; corrupt rows count as skipped.

        ``BEGIN IMMEDIATE`` is taken before scanning, so a concurrent manifest
        writer either lands in this snapshot or upserts after it commits; a
        scan-then-replace window cannot overwrite a newer row with an old one.
        """
        rows: list[tuple[dict[str, Any], Path]] = []
        skipped = 0
        with self._lock:
            conn = self._conn
            if conn.in_transaction:
                conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self.workspace.assets_dir.is_dir():
                    for directory in sorted(self.workspace.assets_dir.iterdir()):
                        manifest_file = directory / _MANIFEST
                        if not directory.is_dir() or not manifest_file.is_file():
                            continue
                        try:
                            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            skipped += 1
                            continue
                        if not _valid_manifest(manifest, directory.name):
                            skipped += 1
                            continue
                        rows.append((manifest, directory))
                conn.execute("DELETE FROM entity_fts")
                conn.execute("DELETE FROM entity")
                for manifest, directory in rows:
                    self._upsert(manifest, directory)
                conn.commit()
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
        return {"indexed": len(rows), "skipped": skipped}

    def upsert_entity(
        self, manifest: dict[str, Any], *, type_: str = "model", provenance: dict[str, Any] | None = None
    ) -> None:
        """Index one manifest (and optional provenance atomically with it)."""
        asset_id = manifest.get("asset_id")
        if not _safe_id(asset_id):
            raise InvalidArgument(
                "manifest without asset_id",
                hint="Catalog rows are keyed by the asset id from asset.json.",
            )
        with self._lock, self._conn:
            self._upsert(manifest, self.workspace.assets_dir / asset_id, type_=type_)
            if provenance is not None:
                self._insert_provenance(asset_id, **provenance)

    def _upsert(self, manifest: dict[str, Any], directory: Path, *, type_: str = "model") -> None:
        revisions = manifest.get("revisions") or []
        tags = json.dumps(manifest.get("tags") or [], ensure_ascii=False)
        meta = json.dumps({"kind": manifest.get("kind"), "revisions": revisions}, ensure_ascii=False)
        rowid = self._conn.execute(
            _UPSERT,
            (
                manifest["asset_id"], type_, manifest.get("name", ""), manifest.get("status", "active"),
                manifest.get("created_at", ""), manifest.get("updated_at", ""), str(directory),
                None, None, tags, meta,
            ),
        ).fetchone()[0]
        # FTS5 has no triggers: keep its row aligned by entity rowid.
        self._conn.execute("DELETE FROM entity_fts WHERE rowid=?", (rowid,))
        self._conn.execute(
            "INSERT INTO entity_fts(rowid, id, name, prompt, tags) VALUES(?,?,?,?,?)",
            (rowid, manifest["asset_id"], manifest.get("name", ""), "\n".join(
                r["prompt"] for r in revisions if isinstance(r, dict) and r.get("prompt")
            ), tags),
        )

    def get(self, entity_id: str) -> dict[str, Any] | None:
        """Return the indexed entity with parsed ``tags``/``meta``, or None."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM entity WHERE id=?", (entity_id,)).fetchone()
        return _entity_dict(row) if row is not None else None

    def record_provenance(self, entity_id: str, *, source_tool: str, prompt: str = "", job_id: str | None = None,
                          provider: str | None = None, model: str | None = None, session_label: str | None = None) -> int:
        """Append a provenance row; returns its id. Append-only, never updated."""
        with self._lock, self._conn:
            return self._insert_provenance(
                entity_id, source_tool=source_tool, prompt=prompt, job_id=job_id,
                provider=provider, model=model, session_label=session_label,
            )

    def _insert_provenance(self, entity_id: str, *, source_tool: str, prompt: str = "", job_id: str | None = None,
                           provider: str | None = None, model: str | None = None, session_label: str | None = None) -> int:
        cursor = self._conn.execute(
            """INSERT INTO provenance(entity_id, source_tool, job_id, prompt, provider, model, session_label, recorded_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (entity_id, source_tool, job_id, prompt, provider, model, session_label, _now()),
        )
        return int(cursor.lastrowid or 0)


__all__ = ["SCHEMA", "Catalog"]
