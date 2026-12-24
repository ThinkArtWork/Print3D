"""Service layer over :mod:`print3d.catalog`: search, facets, detail, controlled writes.

Layering (设计方案 §2): the catalog DB is a disposable index, the manifests on
disk stay the source of truth.  Reads here only touch the index.  The write
methods (:meth:`CatalogService.set_status`, :meth:`CatalogService.set_tags`,
:meth:`CatalogService.rename`) write ``asset.json`` first — atomically, in the
exact format ``AssetStore`` uses — and only then re-index the row, so a later
:meth:`Catalog.rebuild` never loses a change.

Search semantics
----------------
* A ``query`` of 3+ characters goes through the FTS5 trigram index as one
  quoted phrase (CJK-friendly); shorter queries fall back to SQL ``LIKE`` over
  name/tags/meta (the library is small, LIKE is fast enough).
* ``tags`` filters are AND-ed; ``status``/``type_`` are exact matches.
* ``sort`` is a whitelist: ``updated_desc`` / ``updated_asc`` / ``name`` /
  ``created_desc``.
* ``cursor`` is a *documented* offset token — the string form of the row
  offset.  Pass back the ``next_cursor`` from the previous page verbatim; it
  is not stable if the data changes between pages.

Tag governance
--------------
:data:`TAG_VOCABULARY` is the controlled vocabulary v1 (评审决策 2026-12-24).
:meth:`CatalogService.ensure_tag` rejects anything outside it; extending the
vocabulary is a deliberate code change to this constant, never a runtime write.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from .assets import AssetStore, validate_name
from .catalog import Catalog
from .errors import InvalidArgument, NotFound
from .workspace import Workspace, atomic_write_text

#: Controlled tag vocabulary v1.  Extend only by editing this constant —
#: there is deliberately no runtime write path (see the module docstring).
TAG_VOCABULARY = frozenset(
    {"功能件", "灯具", "收纳", "场景", "机械", "无人机", "桌面", "测试", "旧版"}
)

#: Manifest status values (设计方案: active | archived | trashed).
STATUSES = frozenset({"active", "archived", "trashed"})

#: Whitelisted ``search(sort=...)`` values.
SORTS = ("updated_desc", "updated_asc", "name", "created_desc")

_ORDER_BY = {
    "updated_desc": "e.updated_at DESC, e.id DESC",
    "updated_asc": "e.updated_at ASC, e.id ASC",
    "name": "e.name ASC, e.id ASC",
    "created_desc": "e.created_at DESC, e.id DESC",
}

_FTS_CLAUSE = "e.rowid IN (SELECT rowid FROM entity_fts WHERE entity_fts MATCH ?)"
_LIKE_CLAUSE = "(e.name LIKE ? OR e.tags LIKE ? OR e.meta LIKE ?)"

#: Hard cap so a caller cannot drain the whole index in one token-heavy reply.
MAX_LIMIT = 200


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class CatalogService:
    """Read path (search/facets/detail) plus controlled writes over a Catalog.

    Construct with a :class:`~print3d.workspace.Workspace` (the service owns
    and closes its Catalog), or inject an existing Catalog for testing.
    """

    def __init__(
        self, workspace: Workspace | None = None, *, catalog: Catalog | None = None
    ) -> None:
        if catalog is None:
            if workspace is None:
                raise InvalidArgument(
                    "CatalogService needs a workspace or an injected catalog",
                    hint="CatalogService(workspace) or CatalogService(catalog=...)",
                )
            self.catalog = Catalog(workspace)
            self._owns_catalog = True
        else:
            self.catalog = catalog
            self._owns_catalog = False
        self.workspace = self.catalog.workspace
        self._store = AssetStore(self.workspace)

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        """Close the catalog — only when this service created it."""
        if self._owns_catalog:
            self.catalog.close()

    def __enter__(self) -> CatalogService:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def reindex(self) -> dict[str, int]:
        """Full rebuild of the index from the manifests on disk."""
        return self.catalog.rebuild()

    # -- reads ---------------------------------------------------------------
    def search(
        self,
        query: str = "",
        *,
        tags: Iterable[str] | None = None,
        status: str | None = None,
        type_: str = "model",
        sort: str = "updated_desc",
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Search entities; returns ``{"items": [...], "next_cursor": str|absent}``.

        Each item is compact (token-frugal): ``id``, ``name``, ``status``,
        ``tags``, ``updated_at``, ``revisions`` (count), ``latest_revision``.
        ``next_cursor`` is present only when more rows follow; it is an offset
        token — pass it back as ``cursor`` verbatim (see the module docstring).
        """
        if sort not in _ORDER_BY:
            raise InvalidArgument(
                f"Unknown sort: {sort!r}", hint=f"Sorts: {', '.join(SORTS)}."
            )
        if not isinstance(limit, int) or limit <= 0 or limit > MAX_LIMIT:
            raise InvalidArgument(
                f"limit must be an integer in 1..{MAX_LIMIT}", details={"limit": limit}
            )
        if status is not None and status not in STATUSES:
            raise InvalidArgument(
                f"Unknown status: {status!r}", hint=f"Statuses: {', '.join(sorted(STATUSES))}."
            )
        if isinstance(tags, str):
            raise InvalidArgument(
                "tags must be a list of strings", hint='Pass tags=["灯具"], not tags="灯具".'
            )
        tag_list = list(tags or [])
        offset = self._decode_cursor(cursor)

        filters = ["e.type = ?"]
        args: list[Any] = [type_]
        if status is not None:
            filters.append("e.status = ?")
            args.append(status)
        for tag in tag_list:
            if not isinstance(tag, str):
                raise InvalidArgument("tags must be strings", details={"tag": tag})
            filters.append(
                "EXISTS (SELECT 1 FROM json_each(e.tags) jt WHERE jt.value = ?)"
            )
            args.append(tag)

        text = query.strip()
        like = f"%{text}%"
        if not text:
            rows = self._fetch(filters, args, sort, limit, offset)
        elif len(text) >= 3:
            phrase = '"' + text.replace('"', '""') + '"'
            try:
                rows = self._fetch([_FTS_CLAUSE, *filters], [phrase, *args], sort, limit, offset)
            except sqlite3.OperationalError:
                # A pathological query string tripped the FTS parser: degrade to LIKE.
                rows = self._fetch(
                    [*filters, _LIKE_CLAUSE], [*args, like, like, like], sort, limit, offset
                )
        else:
            rows = self._fetch(
                [*filters, _LIKE_CLAUSE], [*args, like, like, like], sort, limit, offset
            )

        result: dict[str, Any] = {"items": [self._compact(row) for row in rows[:limit]]}
        if len(rows) > limit:
            result["next_cursor"] = str(offset + limit)
        return result

    def _fetch(
        self, filters: list[str], args: list[Any], sort: str, limit: int, offset: int
    ) -> list[sqlite3.Row]:
        """One SELECT; fetches ``limit + 1`` rows so the caller sees ``has_more``."""
        sql = (
            f"SELECT e.* FROM entity e WHERE {' AND '.join(filters)} "
            f"ORDER BY {_ORDER_BY[sort]} LIMIT ? OFFSET ?"
        )
        return self.catalog.connection.execute(sql, (*args, limit + 1, offset)).fetchall()

    @staticmethod
    def _decode_cursor(cursor: str | None) -> int:
        if cursor is None:
            return 0
        try:
            offset = int(cursor)
        except (TypeError, ValueError):
            raise InvalidArgument(
                f"Invalid cursor: {cursor!r}",
                hint="Pass back the next_cursor from the previous page verbatim.",
            ) from None
        if offset < 0:
            raise InvalidArgument(
                f"Invalid cursor: {cursor!r}", hint="Cursors are non-negative offsets."
            )
        return offset

    @staticmethod
    def _compact(row: sqlite3.Row) -> dict[str, Any]:
        meta = json.loads(row["meta"]) if row["meta"] else {}
        revisions = meta.get("revisions") or []
        return {
            "id": row["id"],
            "name": row["name"],
            "status": row["status"],
            "tags": json.loads(row["tags"]),
            "updated_at": row["updated_at"],
            "revisions": len(revisions),
            "latest_revision": revisions[-1].get("revision") if revisions else None,
        }

    def facets(self, *, type_: str = "model") -> dict[str, Any]:
        """Sidebar counts for the dashboard: ``{"status": …, "tags": …, "types": …}``.

        ``status``/``tags`` are counted within ``type_``; ``types`` counts
        every entity (the sidebar library dimension).  Three GROUP BY passes,
        never N+1.
        """
        conn = self.catalog.connection
        status = {
            row["status"]: row["n"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM entity WHERE type=? GROUP BY status",
                (type_,),
            )
        }
        tags = {
            row["value"]: row["n"]
            for row in conn.execute(
                "SELECT jt.value AS value, COUNT(*) AS n"
                " FROM entity e, json_each(e.tags) jt WHERE e.type=? GROUP BY jt.value",
                (type_,),
            )
        }
        types = {
            row["type"]: row["n"]
            for row in conn.execute("SELECT type, COUNT(*) AS n FROM entity GROUP BY type")
        }
        return {"status": status, "tags": tags, "types": types}

    def detail(self, entity_id: str) -> dict[str, Any]:
        """Entity (with full ``meta.revisions``) + provenance timeline, oldest first.

        Raises :class:`~print3d.errors.NotFound` for unknown ids.
        """
        entity = self.catalog.get(entity_id)
        if entity is None:
            raise NotFound(
                f"Unknown asset: {entity_id}",
                hint="Use asset_search to find entities, or asset_reindex to refresh the index.",
            )
        rows = self.catalog.connection.execute(
            "SELECT id, source_tool, job_id, prompt, provider, model, session_label, recorded_at"
            " FROM provenance WHERE entity_id=? ORDER BY id",
            (entity_id,),
        ).fetchall()
        return {"entity": entity, "provenance": [dict(row) for row in rows]}

    # -- controlled vocabulary ------------------------------------------------
    def ensure_tag(self, tag: str) -> str:
        """Validate a tag against :data:`TAG_VOCABULARY`; raises otherwise."""
        if tag not in TAG_VOCABULARY:
            raise InvalidArgument(
                f"Tag not in the controlled vocabulary: {tag!r}",
                hint=f"Allowed tags: {', '.join(sorted(TAG_VOCABULARY))}. "
                "To extend the vocabulary, edit TAG_VOCABULARY in src/print3d/catalog_service.py.",
            )
        return tag

    # -- controlled writes (manifest first, then index) -----------------------
    def set_status(self, entity_id: str, status: str) -> dict[str, Any]:
        if status not in STATUSES:
            raise InvalidArgument(
                f"Unknown status: {status!r}", hint=f"Statuses: {', '.join(sorted(STATUSES))}."
            )

        def change(manifest: dict[str, Any]) -> None:
            manifest["status"] = status

        return {**self._mutate(entity_id, change), "status": status}

    def set_tags(self, entity_id: str, tags: Iterable[str]) -> dict[str, Any]:
        if isinstance(tags, str):
            raise InvalidArgument(
                "tags must be a list of strings", hint='Pass tags=["灯具"], not tags="灯具".'
            )
        cleaned: list[str] = []
        for tag in tags:
            if not isinstance(tag, str):
                raise InvalidArgument("tags must be strings", details={"tag": tag})
            self.ensure_tag(tag)
            if tag not in cleaned:
                cleaned.append(tag)

        def change(manifest: dict[str, Any]) -> None:
            manifest["tags"] = cleaned

        return {**self._mutate(entity_id, change), "tags": cleaned}

    def rename(self, entity_id: str, new_name: str) -> dict[str, Any]:
        new_name = validate_name(new_name)

        def change(manifest: dict[str, Any]) -> None:
            manifest["name"] = new_name

        return {**self._mutate(entity_id, change), "name": new_name}

    def _mutate(self, entity_id: str, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """Apply ``change`` to the manifest, write it (the source of truth), re-index.

        The file write uses the same format as ``AssetStore._write_manifest``
        (indent=2, ensure_ascii=False, trailing newline) but is done here to
        avoid coupling to that private method.  Returns ``{"id", "updated_at"}``.
        """
        manifest = self._store.load(entity_id)  # NotFound for unknown ids
        change(manifest)
        manifest["updated_at"] = _now()
        atomic_write_text(
            self._store.manifest_path(entity_id),
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            mode=0o644,
        )
        self.catalog.upsert_entity(manifest)
        return {"id": entity_id, "updated_at": manifest["updated_at"]}


__all__ = ["MAX_LIMIT", "SORTS", "STATUSES", "TAG_VOCABULARY", "CatalogService"]
