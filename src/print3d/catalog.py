"""Rebuildable SQLite index over workspace assets and read-only records.

Asset manifests (`assets/<id>/asset.json`) stay the source of truth for models;
reference images (`references/`), slices (`slices/`) and print jobs (`jobs/`) are
derived from their own JSON records. `<workspace>/catalog.db` is a disposable
index (`entity`, `entity_fts`, append-only `provenance`, `relation`).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import InvalidArgument
from .filelock import exclusive
from .workspace import Workspace

_MANIFEST = "asset.json"  # same as assets.MANIFEST; local literal avoids an assets<->catalog import cycle
_JOB_FILE = "job.json"
_REFERENCE_ID_RE = re.compile(r"^r_[A-Za-z0-9_]{6,64}$")
_SLICE_ID_RE = re.compile(r"^s_[A-Za-z0-9_]{6,64}$")
_JOB_ID_RE = re.compile(r"^j_[A-Za-z0-9_]{4,64}$")
_JOB_STATES = frozenset({"queued", "running", "succeeded", "failed", "cancelled"})
SCHEMA_VERSION = 3
IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif",
}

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


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _num(value: Any) -> int | float | None:
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float):
        if not math.isfinite(value) or abs(value) >= 2**63:
            return None  # SQLite INTEGER is 64-bit; larger values would fail binding
        return int(value) if value.is_integer() else value
    return value if -(2**63) <= value < 2**63 else None


def _basename(value: Any) -> str | None:
    """Safe display filename: never expose absolute or parent paths in the index."""
    text = _str(value)
    if not text:
        return None
    name = text.replace("\\", "/").rsplit("/", 1)[-1]
    return name if _safe_id(name) else None


def _error_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        code, message = _str(value.get("code")), _str(value.get("message"))
        return f"{code}: {message}" if code and message else message or code
    return None


def _iso_ts(value: Any, fallback: Path) -> str:
    """Normalize record timestamps to UTC ISO seconds; fall back to file mtime."""
    if isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            return moment.astimezone(UTC).isoformat(timespec="seconds")
        except (ValueError, OverflowError):
            pass
    try:
        return datetime.fromtimestamp(fallback.stat().st_mtime, UTC).isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return ""


def _read_json(path: Path) -> Any:
    try:
        # utf-8-sig matches JobStore/SliceStore readers, so BOM records stay indexable.
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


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


def _reference_row(directory: Path, meta: Any) -> dict[str, Any] | None:
    file = meta.get("file") if isinstance(meta, dict) else None
    if (
        not isinstance(meta, dict)
        or meta.get("reference_id") != directory.name
        or not _safe_id(file)
        or not (directory / file).is_file()
    ):
        return None
    prompt = _str(meta.get("prompt")) or ""
    name = (prompt.strip() or Path(file).stem or directory.name)[:80]
    created = _iso_ts(meta.get("created_at"), directory)
    image_bytes = _num(meta.get("bytes"))
    if image_bytes is None:
        try:
            image_bytes = (directory / file).stat().st_size
        except OSError:
            image_bytes = None
    return {
        "id": directory.name, "type": "reference", "name": name, "status": "active",
        "created_at": created, "updated_at": created, "path": str(directory),
        "sha256": _str(meta.get("sha256")), "bytes": image_bytes, "tags": [],
        "prompt": prompt,
        "meta": {
            "kind": "reference", "file": file, "prompt": prompt,
            "provider": _str(meta.get("provider")), "model": _str(meta.get("model")),
            "size": _str(meta.get("size")),
            "mime": IMAGE_MIME.get(Path(file).suffix.lower()),
        },
    }


def _scan_references(workspace: Workspace, skipped: list[int]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not workspace.references_dir.is_dir():
        return rows
    for directory in sorted(workspace.references_dir.iterdir()):
        if not directory.is_dir() or not _REFERENCE_ID_RE.match(directory.name):
            continue
        row = _reference_row(directory, _read_json(directory / "meta.json"))
        if row is None:
            skipped[0] += 1
            continue
        rows.append(row)
    return rows


def _scan_slices(workspace: Workspace, asset_names: dict[str, str], skipped: list[int]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not workspace.slices_dir.is_dir():
        return rows
    for directory in sorted(workspace.slices_dir.iterdir()):
        if not directory.is_dir() or not _SLICE_ID_RE.match(directory.name):
            continue
        record = _read_json(directory / "slice.json")
        if not isinstance(record, dict) or record.get("slice_id") != directory.name:
            skipped[0] += 1
            continue
        asset_id = record.get("asset_id")
        if not isinstance(asset_id, str) or not asset_id.startswith("a_") or not _safe_id(asset_id):
            skipped[0] += 1
            continue
        revision, target = _str(record.get("revision")), _str(record.get("target"))
        ok = record.get("ok") is True
        options = record.get("options") if isinstance(record.get("options"), dict) else {}
        effective = record.get("effective_options") if isinstance(record.get("effective_options"), dict) else {}
        gcode_raw = record.get("gcode") if isinstance(record.get("gcode"), dict) else {}
        gcode_file = _basename(gcode_raw.get("file"))
        gcode = {
            "file": gcode_file, "bytes": _num(gcode_raw.get("bytes")),
            "sha256": _str(gcode_raw.get("sha256")),
        } if gcode_file else None
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        created = _iso_ts(record.get("created_at"), directory)
        name = " · ".join(str(part) for part in (asset_names.get(asset_id) or asset_id, revision, target) if part)
        rows.append({
            "id": directory.name, "type": "slice", "name": (name or directory.name)[:120],
            "status": "succeeded" if ok else "failed",
            "created_at": created, "updated_at": created, "path": str(directory),
            "sha256": gcode["sha256"] if gcode else None, "bytes": gcode["bytes"] if gcode else None,
            "tags": [], "prompt": "",
            "meta": {
                "kind": "slice", "asset_id": asset_id, "revision": revision, "target": target,
                "printer_model": _str(record.get("printer_model")), "ok": ok,
                "duration_s": _num(record.get("duration_s")), "error": _error_text(record.get("error")),
                "material": _str(options.get("material", effective.get("material"))),
                "layer_height": _num(options.get("layer_height", effective.get("layer_height"))),
                "infill_density": _num(options.get("infill_density", effective.get("infill_density"))),
                "gcode": gcode, "estimated_seconds": _num(metadata.get("estimated_seconds")),
                "total_layers": _num(metadata.get("total_layers")),
            },
        })
    return rows


def _scan_prints(
    workspace: Workspace, asset_names: dict[str, str], slice_info: dict[str, dict[str, Any]], skipped: list[int]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not workspace.jobs_dir.is_dir():
        return rows
    for directory in sorted(workspace.jobs_dir.iterdir()):
        if not directory.is_dir() or not _JOB_ID_RE.match(directory.name):
            continue
        record = _read_json(directory / _JOB_FILE)
        if not isinstance(record, dict) or record.get("job_id") != directory.name:
            skipped[0] += 1
            continue
        if record.get("kind") != "print.send":  # other job kinds stay out of the print library
            continue
        state = record.get("state")
        if state not in _JOB_STATES:
            skipped[0] += 1
            continue
        params = record.get("params") if isinstance(record.get("params"), dict) else {}
        result = record.get("result") if isinstance(record.get("result"), dict) else {}
        error = record.get("error")
        slice_id = _str(params.get("slice_id")) or _str(result.get("slice_id"))
        info = slice_info.get(slice_id, {}) if slice_id else {}
        asset_id = info.get("asset_id")
        printer_id = (
            _str(params.get("printer_id")) or _str(result.get("printer_id"))
            or _str(record.get("provider")) or "unknown"
        )
        base = asset_names.get(asset_id) if isinstance(asset_id, str) else None
        base = base or (slice_id or "打印")
        created = _iso_ts(record.get("created_at"), directory)
        finished = _str(record.get("finished_at"))
        updated = _iso_ts(finished or record.get("updated_at") or record.get("created_at"), directory)
        rows.append({
            "id": directory.name, "type": "print", "name": f"{base} · {printer_id}"[:120],
            "status": state, "created_at": created, "updated_at": updated, "path": str(directory),
            "sha256": _str(result.get("sha256")), "bytes": _num(result.get("bytes")),
            "tags": [], "prompt": "",
            "meta": {
                "kind": "print", "printer_id": printer_id, "slice_id": slice_id,
                "asset_id": asset_id if isinstance(asset_id, str) else None,
                "revision": info.get("revision"),
                "started": bool(params.get("start")), "flow_calibrate": bool(params.get("flow_calibrate")),
                "filename": _basename(result.get("filename")) or _basename(params.get("filename")),
                "transport": _str(result.get("transport")),
                "error": _error_text(error),
                "error_code": _str(error.get("code")) if isinstance(error, dict) else None,
                "duration_seconds": _num(record.get("duration_seconds")), "finished_at": finished,
            },
        })
    return rows


def _link_relations(conn: sqlite3.Connection, models: list[dict[str, Any]]) -> None:
    """Rebuild symmetric edges for ``models`` from their manifests and the indexed rows.

    References, slices and prints are read back from ``entity``, so an incremental
    ``upsert_entity`` refreshes the model's edges without a full rebuild.
    """
    model_ids = {manifest["asset_id"] for manifest in models}
    refs = conn.execute("SELECT id, sha256 FROM entity WHERE type='reference'").fetchall()
    ref_ids = {row["id"] for row in refs}
    refs_by_sha: dict[str, list[str]] = {}
    for row in refs:
        if row["sha256"]:
            refs_by_sha.setdefault(row["sha256"], []).append(row["id"])
    edges: set[tuple[str, str, str]] = set()

    for manifest in models:
        model_id = manifest["asset_id"]
        for revision in manifest.get("revisions") or []:
            reference = revision.get("reference") if isinstance(revision, dict) else None
            if not isinstance(reference, dict):
                continue
            meta = reference.get("meta") if isinstance(reference.get("meta"), dict) else {}
            declared = meta.get("reference_id")
            sha = reference.get("sha256") or meta.get("sha256")
            matched = set(refs_by_sha.get(sha, ())) if isinstance(sha, str) else set()
            if isinstance(declared, str) and declared in ref_ids:
                matched.add(declared)
            for ref_id in matched:
                edges.update({(model_id, ref_id, "reference"), (ref_id, model_id, "model")})
    slices = conn.execute("SELECT id, meta FROM entity WHERE type='slice'").fetchall()
    slice_ids = {row["id"] for row in slices}
    for row in slices:
        model_id = json.loads(row["meta"]).get("asset_id")
        if model_id in model_ids:
            edges.update({(model_id, row["id"], "slice"), (row["id"], model_id, "model")})
    for row in conn.execute("SELECT id, meta FROM entity WHERE type='print'"):
        meta = json.loads(row["meta"])
        slice_id, asset_id = meta.get("slice_id"), meta.get("asset_id")
        if slice_id in slice_ids:
            edges.update({(row["id"], slice_id, "slice"), (slice_id, row["id"], "print")})
        if asset_id in model_ids:
            edges.update({(row["id"], asset_id, "model"), (asset_id, row["id"], "print")})
    for model_id in model_ids:
        conn.execute("DELETE FROM relation WHERE from_id=? OR to_id=?", (model_id, model_id))
    conn.executemany(
        "INSERT OR IGNORE INTO relation(from_id, to_id, kind) VALUES(?,?,?)", sorted(edges)
    )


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
        """Run DDL once per DB (v3 indexes references, slices and print jobs), not on every MCP call."""
        with exclusive(self.path), self._lock:
            if self._conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
                return
            fts_cols = [r[1] for r in self._conn.execute("PRAGMA table_info(entity_fts)")]
            stale_fts = bool(fts_cols) and "id" not in fts_cols
            if stale_fts:
                self._conn.execute("DROP TABLE entity_fts")
            self._conn.executescript(SCHEMA)
            if self._conn.in_transaction:
                self._conn.commit()
            # Always rebuild on migration: an earlier attempt may have died after
            # the DDL but before the rebuild. Only mark the new version after it succeeds.
            self.rebuild()
            self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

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
        """Atomically re-index models and read-only records from disk; bad rows count as skipped.

        ``BEGIN IMMEDIATE`` is taken before scanning, so a concurrent manifest
        writer either lands in this snapshot or upserts after it commits; a
        scan-then-replace window cannot overwrite a newer row with an old one.
        """
        models: list[tuple[dict[str, Any], Path]] = []
        skipped = [0]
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
                            skipped[0] += 1
                            continue
                        if not _valid_manifest(manifest, directory.name):
                            skipped[0] += 1
                            continue
                        models.append((manifest, directory))
                asset_names = {m.get("asset_id"): m.get("name", "") for m, _ in models}
                references = _scan_references(self.workspace, skipped)
                slices = _scan_slices(self.workspace, asset_names, skipped)
                prints = _scan_prints(
                    self.workspace, asset_names, {row["id"]: row["meta"] for row in slices}, skipped
                )
                conn.execute("DELETE FROM entity_fts")
                conn.execute("DELETE FROM entity")
                conn.execute("DELETE FROM relation")
                for manifest, directory in models:
                    self._upsert(manifest, directory)
                for row in (*references, *slices, *prints):
                    self._upsert_row(row)
                _link_relations(conn, [manifest for manifest, _ in models])
                conn.commit()
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
        return {"indexed": len(models) + len(references) + len(slices) + len(prints), "skipped": skipped[0]}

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
            if type_ == "model":
                _link_relations(self._conn, [manifest])
            if provenance is not None:
                self._insert_provenance(asset_id, **provenance)

    def upsert_reference(self, meta: dict[str, Any]) -> None:
        """Index one freshly written reference so the live dashboard sees it without a rebuild."""
        reference_id = meta.get("reference_id") if isinstance(meta, dict) else None
        if not isinstance(reference_id, str) or not _REFERENCE_ID_RE.match(reference_id):
            raise InvalidArgument("reference metadata has an invalid reference_id")
        row = _reference_row(self.workspace.references_dir / reference_id, meta)
        if row is None:
            raise InvalidArgument(f"reference {reference_id} has no safe image file")
        with self._lock, self._conn:
            self._upsert_row(row)

    def _upsert(self, manifest: dict[str, Any], directory: Path, *, type_: str = "model") -> None:
        revisions = manifest.get("revisions") or []
        self._upsert_row({
            "id": manifest["asset_id"], "type": type_, "name": manifest.get("name", ""),
            "status": manifest.get("status", "active"), "created_at": manifest.get("created_at", ""),
            "updated_at": manifest.get("updated_at", ""), "path": str(directory),
            "sha256": None, "bytes": None, "tags": manifest.get("tags") or [],
            "meta": {"kind": manifest.get("kind"), "revisions": revisions},
            "prompt": "\n".join(
                r["prompt"] for r in revisions if isinstance(r, dict) and r.get("prompt")
            ),
        })

    def _upsert_row(self, row: dict[str, Any]) -> None:
        tags = json.dumps(row.get("tags") or [], ensure_ascii=False)
        meta = json.dumps(row["meta"], ensure_ascii=False)
        rowid = self._conn.execute(
            _UPSERT,
            (
                row["id"], row["type"], row["name"], row["status"], row["created_at"], row["updated_at"],
                row["path"], row.get("sha256"), row.get("bytes"), tags, meta,
            ),
        ).fetchone()[0]
        # FTS5 has no triggers: keep its row aligned by entity rowid.
        self._conn.execute("DELETE FROM entity_fts WHERE rowid=?", (rowid,))
        self._conn.execute(
            "INSERT INTO entity_fts(rowid, id, name, prompt, tags) VALUES(?,?,?,?,?)",
            (rowid, row["id"], row["name"], row.get("prompt", ""), tags),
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


__all__ = ["IMAGE_MIME", "SCHEMA", "SCHEMA_VERSION", "Catalog"]
