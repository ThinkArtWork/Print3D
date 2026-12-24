"""Rebuildable asset catalog: a SQLite index derived from the workspace files.

The manifests on disk (``assets/<id>/asset.json``) stay the source of truth;
the catalog at ``<workspace>/catalog.db`` is a disposable, rebuildable index
over them:

* ``entity``     — one row per asset (P1 indexes ``type='model'`` only)
* ``entity_fts`` — FTS5 trigram index over name/prompt/tags (CJK-friendly)
* ``provenance`` — append-only record of how an entity came to be
* ``relation``   — reserved edges between entities (unused in P1)

:meth:`Catalog.rebuild` re-scans the assets directory and is idempotent; a
corrupted manifest is skipped, never fatal.  Deleting an asset directory and
rebuilding drops its row (provenance history is kept).  All public methods
take an internal lock, so one instance can be shared across threads.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .assets import MANIFEST
from .errors import InvalidArgument
from .workspace import Workspace

SCHEMA = """
CREATE TABLE IF NOT EXISTS entity (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT '',
  path TEXT NOT NULL DEFAULT '',
  sha256 TEXT,
  bytes INTEGER,
  tags TEXT NOT NULL DEFAULT '[]',
  meta TEXT NOT NULL DEFAULT '{}'
);
CREATE VIRTUAL TABLE IF NOT EXISTS entity_fts USING fts5(
  name, prompt, tags, tokenize='trigram');
CREATE TABLE IF NOT EXISTS provenance (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_id TEXT NOT NULL,
  source_tool TEXT NOT NULL DEFAULT '',
  job_id TEXT,
  prompt TEXT NOT NULL DEFAULT '',
  provider TEXT,
  model TEXT,
  session_label TEXT,
  recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relation (
  from_id TEXT NOT NULL,
  to_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  PRIMARY KEY (from_id, to_id, kind)
);
CREATE INDEX IF NOT EXISTS idx_entity_type_status ON entity(type, status);
CREATE INDEX IF NOT EXISTS idx_provenance_entity ON provenance(entity_id);
"""

_UPSERT = """
INSERT INTO entity(id, type, name, status, created_at, updated_at, path,
                   sha256, bytes, tags, meta)
VALUES(?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(id) DO UPDATE SET
  type=excluded.type, name=excluded.name, status=excluded.status,
  created_at=excluded.created_at, updated_at=excluded.updated_at,
  path=excluded.path, sha256=excluded.sha256, bytes=excluded.bytes,
  tags=excluded.tags, meta=excluded.meta
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _entity_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["tags"] = json.loads(data["tags"])
    data["meta"] = json.loads(data["meta"])
    return data


class Catalog:
    """SQLite index over the workspace assets; see the module docstring."""

    def __init__(self, workspace: Workspace, path: Path | None = None) -> None:
        self.workspace = workspace
        self.path = Path(path) if path is not None else workspace.root / "catalog.db"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._conn.executescript(SCHEMA)

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Catalog:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def connection(self) -> sqlite3.Connection:
        """Raw read access for the service layer; writes go through methods."""
        return self._conn

    # -- indexing ----------------------------------------------------------
    def rebuild(self) -> dict[str, int]:
        """Re-index every asset directory; returns ``{"indexed", "skipped"}``."""
        indexed = skipped = 0
        seen: list[str] = []
        with self._lock, self._conn:
            if self.workspace.assets_dir.is_dir():
                for directory in sorted(self.workspace.assets_dir.iterdir()):
                    if not directory.is_dir() or not (directory / MANIFEST).is_file():
                        continue
                    try:
                        manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
                        if not isinstance(manifest, dict) or not manifest.get("asset_id"):
                            raise ValueError("manifest without asset_id")
                    except (OSError, ValueError):
                        skipped += 1
                        continue
                    self._upsert(manifest, directory)
                    indexed += 1
                    seen.append(manifest["asset_id"])
            if seen:
                marks = ",".join("?" * len(seen))
                self._conn.execute(f"DELETE FROM entity WHERE id NOT IN ({marks})", seen)
            else:
                self._conn.execute("DELETE FROM entity")
            self._conn.execute(
                "DELETE FROM entity_fts WHERE rowid NOT IN (SELECT rowid FROM entity)"
            )
        return {"indexed": indexed, "skipped": skipped}

    def upsert_entity(
        self, manifest: dict[str, Any], *, type_: str = "model"
    ) -> None:
        """Index one manifest (the write hook's entry point after a save)."""
        if not manifest.get("asset_id"):
            raise InvalidArgument(
                "manifest without asset_id",
                hint="Catalog rows are keyed by the asset id from asset.json.",
            )
        directory = self.workspace.assets_dir / manifest["asset_id"]
        with self._lock, self._conn:
            self._upsert(manifest, directory, type_=type_)

    def _upsert(
        self, manifest: dict[str, Any], directory: Path, *, type_: str = "model"
    ) -> None:
        asset_id = manifest["asset_id"]
        revisions = manifest.get("revisions") or []
        prompts = [
            rev.get("prompt", "")
            for rev in revisions
            if isinstance(rev, dict) and rev.get("prompt")
        ]
        tags = json.dumps(manifest.get("tags") or [], ensure_ascii=False)
        meta = json.dumps(
            {"kind": manifest.get("kind"), "revisions": revisions}, ensure_ascii=False
        )
        self._conn.execute(
            _UPSERT,
            (
                asset_id,
                type_,
                manifest.get("name", ""),
                manifest.get("status", "active"),
                manifest.get("created_at", ""),
                manifest.get("updated_at", ""),
                str(directory),
                None,
                None,
                tags,
                meta,
            ),
        )
        row = self._conn.execute(
            "SELECT rowid FROM entity WHERE id=?", (asset_id,)
        ).fetchone()
        # FTS5 has no triggers: keep its row aligned by rowid.
        self._conn.execute("DELETE FROM entity_fts WHERE rowid=?", (row["rowid"],))
        self._conn.execute(
            "INSERT INTO entity_fts(rowid, name, prompt, tags) VALUES(?,?,?,?)",
            (row["rowid"], manifest.get("name", ""), "\n".join(prompts), tags),
        )

    # -- reads ---------------------------------------------------------------
    def get(self, entity_id: str) -> dict[str, Any] | None:
        """Return the indexed entity with parsed ``tags``/``meta``, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM entity WHERE id=?", (entity_id,)
            ).fetchone()
        return _entity_dict(row) if row is not None else None

    # -- provenance ------------------------------------------------------------
    def record_provenance(
        self,
        entity_id: str,
        *,
        source_tool: str,
        prompt: str = "",
        job_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        session_label: str | None = None,
    ) -> int:
        """Append a provenance row; returns its id.  Append-only, never updated."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """INSERT INTO provenance(entity_id, source_tool, job_id, prompt,
                                          provider, model, session_label, recorded_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (
                    entity_id,
                    source_tool,
                    job_id,
                    prompt,
                    provider,
                    model,
                    session_label,
                    _now(),
                ),
            )
            return int(cursor.lastrowid or 0)


__all__ = ["SCHEMA", "Catalog"]
