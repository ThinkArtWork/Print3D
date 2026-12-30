"""Service layer over :mod:`print3d.catalog`: search, facets, detail and controlled writes.

Manifests on disk are the source of truth. Reads use the index; writes are locked
with ``exclusive``, written manifest-first in ``AssetStore`` format, then indexed.
``cursor`` is a stringified row offset (unstable if data changes between pages).
Tags for writes are restricted to ``TAG_VOCABULARY`` (extend it in code only).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from .assets import AssetStore, validate_name
from .catalog import Catalog
from .errors import InvalidArgument, NotFound
from .filelock import exclusive
from .workspace import Workspace, atomic_write_text

TAG_VOCABULARY = frozenset(
    {"功能件", "灯具", "收纳", "场景", "机械", "无人机", "桌面", "测试", "旧版"}
)
TYPES = ("model", "reference", "slice", "print")
STATUSES = frozenset({"active", "archived", "trashed"})
STATUS_BY_TYPE = {
    "model": STATUSES,
    "reference": frozenset({"active"}),
    "slice": frozenset({"succeeded", "failed"}),
    "print": frozenset({"queued", "running", "succeeded", "failed", "cancelled"}),
}
SORTS = ("updated_desc", "updated_asc", "name", "created_desc")
MAX_LIMIT = 200
MAX_OFFSET = 1_000_000
_ENTITY_ID_RE = re.compile(r"^(?:a_[A-Za-z0-9_]{6,64}|r_[A-Za-z0-9_]{6,64}|s_[A-Za-z0-9_]{6,64}|j_[A-Za-z0-9_]{4,64})$")

_ORDER_BY = {
    "updated_desc": "e.updated_at DESC, e.id DESC",
    "updated_asc": "e.updated_at ASC, e.id ASC",
    "name": "e.name ASC, e.id ASC",
    "created_desc": "e.created_at DESC, e.id DESC",
}
_FTS = "e.rowid IN (SELECT rowid FROM entity_fts WHERE entity_fts MATCH ?)"
_LIKE = (
    "(e.id LIKE ? ESCAPE '\\' OR e.name LIKE ? ESCAPE '\\' OR e.tags LIKE ? ESCAPE '\\' OR e.rowid IN "
    "(SELECT rowid FROM entity_fts WHERE prompt LIKE ? ESCAPE '\\'))"
)
# Project compact items in SQL so search never transfers/parses full revision blobs.
_COMPACT_COLS = (
    "e.id, e.name, e.status, e.updated_at, e.tags, "
    "COALESCE(json_array_length(e.meta, '$.revisions'), 0) AS rev_count, "
    "CASE WHEN json_array_length(e.meta, '$.revisions') THEN json_extract(e.meta, "
    "'$.revisions[' || (json_array_length(e.meta, '$.revisions') - 1) || '].revision') END AS latest_revision"
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _like_pattern(text: str) -> str:
    """Escape LIKE wildcards so a user query searches for its literal text."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _check_type(type_: str) -> str:
    if type_ not in TYPES:
        raise InvalidArgument(f"Unknown type: {type_!r}", hint=f"Types: {', '.join(TYPES)}.")
    return type_


class CatalogService:
    """Read path plus controlled writes over a Catalog (optionally injected)."""

    def __init__(self, workspace: Workspace | None = None, *, catalog: Catalog | None = None) -> None:
        if catalog is None:
            if workspace is None:
                raise InvalidArgument(
                    "CatalogService needs a workspace or an injected catalog",
                    hint="CatalogService(workspace) or CatalogService(catalog=...)",
                )
            catalog, self._owns_catalog = Catalog(workspace), True
        else:
            self._owns_catalog = False
        self.catalog = catalog
        self.workspace = catalog.workspace
        self._store = AssetStore(self.workspace)

    def close(self) -> None:
        if self._owns_catalog:
            self.catalog.close()

    def __enter__(self) -> CatalogService:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def reindex(self) -> dict[str, int]:
        """Full rebuild of the index from the manifests on disk."""
        return self.catalog.rebuild()

    def search(self, query: str = "", *, tags: Iterable[str] | None = None, status: str | None = None,
               type_: str = "model", sort: str = "updated_desc", limit: int = 20,
               cursor: str | None = None) -> dict[str, Any]:
        """Compact search items (``id``, ``name``, ``status``, ``tags``, ``updated_at``, counts)."""
        _check_type(type_)
        if sort not in _ORDER_BY:
            raise InvalidArgument(f"Unknown sort: {sort!r}", hint=f"Sorts: {', '.join(SORTS)}.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise InvalidArgument(f"limit must be an integer in 1..{MAX_LIMIT}", details={"limit": limit})
        allowed_statuses = STATUS_BY_TYPE[type_]
        if status is not None and status not in allowed_statuses:
            raise InvalidArgument(
                f"Unknown status: {status!r}", hint=f"Statuses: {', '.join(sorted(allowed_statuses))}."
            )
        if isinstance(tags, str):
            raise InvalidArgument("tags must be a list of strings", hint='Pass tags=["灯具"], not tags="灯具".')
        try:
            tag_list = list(tags or [])
        except TypeError:
            raise InvalidArgument("tags must be a list of strings") from None
        if any(not isinstance(t, str) for t in tag_list):
            raise InvalidArgument("tags must be strings", details={"tag": next(t for t in tag_list if not isinstance(t, str))})

        offset = self._decode_cursor(cursor)
        filters, args = ["e.type = ?"], [type_]
        if status is not None:
            filters.append("e.status = ?")
            args.append(status)
        for tag in dict.fromkeys(tag_list):
            filters.append("EXISTS (SELECT 1 FROM json_each(e.tags) jt WHERE jt.value = ?)")
            args.append(tag)

        text = (query or "").strip()
        like = _like_pattern(text)
        if text and _ENTITY_ID_RE.fullmatch(text):
            rows = self._fetch(["e.id = ?", *filters], [text, *args], sort, limit, offset)
        elif text and len(text) < 3:
            rows = self._fetch([_LIKE, *filters], [like] * 4 + args, sort, limit, offset)
        elif text:
            try:
                rows = self._fetch(
                    [_FTS, *filters], ['"' + text.replace('"', '""') + '"', *args], sort, limit, offset
                )
            except sqlite3.OperationalError:
                rows = self._fetch([_LIKE, *filters], [like] * 4 + args, sort, limit, offset)
        else:
            rows = self._fetch(filters, args, sort, limit, offset)

        result: dict[str, Any] = {"items": [self._compact(r) for r in rows[:limit]]}
        if len(rows) > limit:
            result["next_cursor"] = str(offset + limit)
        return result

    def _fetch(self, filters: list[str], args: list[Any], sort: str, limit: int, offset: int) -> list[sqlite3.Row]:
        # Page rowids first: project JSON meta only for the final page, never all matches.
        inner = f"SELECT e.rowid AS rid FROM entity e WHERE {' AND '.join(filters)} ORDER BY {_ORDER_BY[sort]} LIMIT ? OFFSET ?"
        sql = f"SELECT {_COMPACT_COLS} FROM ({inner}) AS p JOIN entity e ON e.rowid = p.rid ORDER BY {_ORDER_BY[sort]}"
        with self.catalog._lock:
            return self.catalog.connection.execute(sql, (*args, limit + 1, offset)).fetchall()

    @staticmethod
    def _decode_cursor(cursor: str | None) -> int:
        try:
            offset = int(cursor) if cursor is not None else 0
        except (TypeError, ValueError):
            raise InvalidArgument(
                f"Invalid cursor: {cursor!r}", hint="Pass back the next_cursor from the previous page verbatim."
            ) from None
        if offset < 0 or offset > MAX_OFFSET:
            raise InvalidArgument(
                f"Invalid cursor: {cursor!r}",
                hint=f"Cursors are offsets from 0 to {MAX_OFFSET}.",
            )
        return offset

    @staticmethod
    def _compact(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "status": row["status"],
            "tags": json.loads(row["tags"]), "updated_at": row["updated_at"],
            "revisions": row["rev_count"],
            "latest_revision": row["latest_revision"] if row["rev_count"] else None,
        }

    def facets(self, *, type_: str = "model") -> dict[str, Any]:
        """Sidebar counts: ``{"status": …, "tags": …, "types": …}`` (3 GROUP BYs, no N+1)."""
        _check_type(type_)
        with self.catalog._lock:
            conn = self.catalog.connection
            status = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM entity WHERE type=? GROUP BY status", (type_,)
            )}
            tags = {r["value"]: r["n"] for r in conn.execute(
                "SELECT jt.value AS value, COUNT(*) AS n FROM entity e NOT INDEXED, json_each(e.tags) jt "
                "WHERE e.type=? GROUP BY jt.value", (type_,)
            )}
            types = {r["type"]: r["n"] for r in conn.execute("SELECT type, COUNT(*) AS n FROM entity GROUP BY type")}
        return {"status": status, "tags": tags, "types": types}

    def relations(self, entity_id: str) -> list[dict[str, Any]]:
        """Entities linked to ``entity_id`` (both directions are stored by the indexer)."""
        with self.catalog._lock:
            rows = self.catalog.connection.execute(
                f"SELECT {_COMPACT_COLS}, e.type, r.kind FROM relation r JOIN entity e ON e.id = r.to_id "
                "WHERE r.from_id = ? ORDER BY e.type, e.updated_at DESC, e.id", (entity_id,)
            ).fetchall()
        return [{**self._compact(row), "type": row["type"], "relation": row["kind"]} for row in rows]

    def detail(self, entity_id: str) -> dict[str, Any]:
        """Entity (full ``meta.revisions``) plus provenance oldest first; NotFound if unknown."""
        with self.catalog._lock:
            entity = self.catalog.get(entity_id)
            if entity is None:
                raise NotFound(
                    f"Unknown asset: {entity_id}",
                    hint="Use asset_search to find entities, or asset_reindex to refresh the index.",
                )
            rows = self.catalog.connection.execute(
                "SELECT id, source_tool, job_id, prompt, provider, model, session_label, recorded_at"
                " FROM provenance WHERE entity_id=? ORDER BY id", (entity_id,)
            ).fetchall()
        return {"entity": entity, "provenance": [dict(row) for row in rows]}

    def ensure_tag(self, tag: str) -> str:
        """Validate a tag against :data:`TAG_VOCABULARY`; raises otherwise."""
        if tag not in TAG_VOCABULARY:
            raise InvalidArgument(
                f"Tag not in the controlled vocabulary: {tag!r}",
                hint=f"Allowed tags: {', '.join(sorted(TAG_VOCABULARY))}.",
            )
        return tag

    def set_status(self, entity_id: str, status: str) -> dict[str, Any]:
        if status not in STATUSES:
            raise InvalidArgument(f"Unknown status: {status!r}", hint=f"Statuses: {', '.join(sorted(STATUSES))}.")
        return {**self._mutate(entity_id, lambda m: m.update(status=status), "asset_status"), "status": status}

    def set_tags(self, entity_id: str, tags: Iterable[str]) -> dict[str, Any]:
        if isinstance(tags, str):
            raise InvalidArgument("tags must be a list of strings", hint='Pass tags=["灯具"], not tags="灯具".')
        try:
            cleaned = list(dict.fromkeys(tags))
        except TypeError:
            raise InvalidArgument("tags must be a list of strings") from None
        for tag in cleaned:
            if not isinstance(tag, str):
                raise InvalidArgument("tags must be strings", details={"tag": tag})
            self.ensure_tag(tag)
        return {**self._mutate(entity_id, lambda m: m.update(tags=cleaned), "asset_tag"), "tags": cleaned}

    def rename(self, entity_id: str, new_name: str) -> dict[str, Any]:
        new_name = validate_name(new_name)
        return {**self._mutate(entity_id, lambda m: m.update(name=new_name), "asset_rename"), "name": new_name}

    def _mutate(self, entity_id: str, change: Callable[[dict[str, Any]], None], source_tool: str = "") -> dict[str, Any]:
        """Locked manifest-first update, then index + provenance (same DB order)."""
        path = self._store.manifest_path(entity_id)  # validates asset_id and resolves NotFound below
        with exclusive(path):
            manifest = self._store.load(entity_id)
            change(manifest)
            manifest["updated_at"] = _now()
            atomic_write_text(path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", mode=0o644)
            self.catalog.upsert_entity(
                manifest, provenance={"source_tool": source_tool} if source_tool else None
            )
        return {"id": entity_id, "updated_at": manifest["updated_at"]}


__all__ = ["MAX_LIMIT", "SORTS", "STATUSES", "STATUS_BY_TYPE", "TAG_VOCABULARY", "TYPES", "CatalogService"]
