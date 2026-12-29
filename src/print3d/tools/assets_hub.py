"""MCP tools: the asset hub — search, detail, controlled edits and reindex.

Reads use :class:`~print3d.catalog_service.CatalogService`; writes are manifest-first
behind exact confirmation strings. Handlers keep their short-lived service pattern
so callers can share an MCP server with a live dashboard on the same workspace.
"""

from __future__ import annotations

from functools import wraps
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from ..assets import AssetStore, validate_asset_id
from ..catalog_service import CatalogService
from ..errors import ConfirmationMismatch, InvalidArgument, Print3DError
from ..runtime import Runtime, tool_error


def _safe(fn: Any) -> Any:
    """Keep direct-call error envelopes for expected domain errors."""
    @wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except Print3DError as exc:
            return tool_error(exc)
    return wrapped


def _require_confirm(confirm: str, expected: str) -> None:
    if confirm != expected:
        raise ConfirmationMismatch(
            f"confirm must be exactly {expected!r}", details={"expected": expected}
        )


def _slim_detail(data: dict[str, Any]) -> dict[str, Any]:
    """Keep envelope/entity/revision paths, dropping bulky build logs and empty provenance fields."""
    entity = {k: v for k, v in data["entity"].items() if k != "meta"}
    meta = data["entity"].get("meta") or {}
    entity["meta"] = {
        "kind": meta.get("kind"),
        "revisions": [
            {k: r[k] for k in ("revision", "created_at", "status", "prompt", "model")
             if r.get(k) is not None and r.get(k) != ""}
            for r in meta.get("revisions") or [] if isinstance(r, dict)
        ],
    }
    prov = [{k: v for k, v in row.items() if v is not None and v != ""} for row in data["provenance"]]
    return {"entity": entity, "provenance": prov}


# MCP defaults openWorldHint/destructiveHint to true and idempotentHint to false; keep the real semantics explicit.
_READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="asset_list",
        description="List assets (tag/status filter, cursor paging). Read-only.",
        annotations=_READ,
    )
    @_safe
    def asset_list(limit: int = 20, tags: list[str] | None = None, status: str = "", cursor: str | None = None) -> dict[str, Any]:
        if not 1 <= int(limit) <= 200:
            raise InvalidArgument("limit must be between 1 and 200")
        if not tags and not status and cursor is None:
            return {"ok": True, "writes_performed": False, "assets": AssetStore(rt.workspace).list(limit=int(limit))}
        with CatalogService(rt.workspace) as svc:
            page = svc.search("", tags=tags, status=status or None, limit=int(limit), cursor=cursor)
        payload: dict[str, Any] = {
            "ok": True, "writes_performed": False,
            "assets": [{"asset_id": i["id"], **{k: i[k] for k in ("name", "status", "tags", "revisions", "latest_revision", "updated_at")}} for i in page["items"]],
        }
        if "next_cursor" in page:
            payload["next_cursor"] = page["next_cursor"]
        return payload

    @server.tool(
        name="asset_search",
        description="Search assets by name, prompt, tag or ID. Read-only.",
        annotations=_READ,
    )
    @_safe
    def asset_search(query: str = "", tags: list[str] | None = None, status: str = "", sort: str = "updated_desc",
                     limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
        with CatalogService(rt.workspace) as svc:
            page = svc.search(query, tags=tags, status=status or None, sort=sort, limit=int(limit), cursor=cursor)
        return {"ok": True, "writes_performed": False, **page}

    @server.tool(
        name="asset_detail",
        description="Asset record, revisions and provenance; compact=True omits build logs. Read-only.",
        annotations=_READ,
    )
    @_safe
    def asset_detail(asset_id: str, compact: bool = False) -> dict[str, Any]:
        validate_asset_id(asset_id)
        with CatalogService(rt.workspace) as svc:
            data = svc.detail(asset_id)
        if data["entity"].get("path"):
            data["entity"]["path"] = rt.workspace.rel(data["entity"]["path"])
        if compact:
            data = _slim_detail(data)
        return {"ok": True, "writes_performed": False, "asset_id": asset_id, **data}

    @server.tool(
        name="asset_status",
        description="Set status active|archived|trashed. confirm='STATUS <asset_id> <status>'.",
        annotations=_WRITE,
    )
    @_safe
    def asset_status(asset_id: str, status: str, confirm: str) -> dict[str, Any]:
        validate_asset_id(asset_id)
        _require_confirm(confirm, f"STATUS {asset_id} {status}")
        with CatalogService(rt.workspace) as svc:
            r = svc.set_status(asset_id, status)
        return {"ok": True, "writes_performed": True, "asset_id": r["id"], "updated_at": r["updated_at"], "status": r["status"]}

    @server.tool(
        name="asset_tag",
        description="Replace controlled tags ([] clears). confirm='TAG <id> <t1,t2>' or 'TAG <id>'.",
        annotations=_WRITE,
    )
    @_safe
    def asset_tag(asset_id: str, tags: list[str], confirm: str) -> dict[str, Any]:
        validate_asset_id(asset_id)
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise InvalidArgument("tags must be a list of strings", hint='Pass tags=["灯具"], not tags="灯具".')
        expected = f"TAG {asset_id} {','.join(tags)}" if tags else f"TAG {asset_id}"
        _require_confirm(confirm, expected)
        with CatalogService(rt.workspace) as svc:
            r = svc.set_tags(asset_id, tags)
        return {"ok": True, "writes_performed": True, "asset_id": r["id"], "updated_at": r["updated_at"], "tags": r["tags"]}

    @server.tool(
        name="asset_rename",
        description="Rename (2-41 chars a-z0-9-_). confirm='RENAME <asset_id> <name>'.",
        annotations=_WRITE,
    )
    @_safe
    def asset_rename(asset_id: str, new_name: str, confirm: str) -> dict[str, Any]:
        validate_asset_id(asset_id)
        _require_confirm(confirm, f"RENAME {asset_id} {new_name}")
        with CatalogService(rt.workspace) as svc:
            r = svc.rename(asset_id, new_name)
        return {"ok": True, "writes_performed": True, "asset_id": r["id"], "updated_at": r["updated_at"], "name": r["name"]}

    @server.tool(
        name="asset_reindex",
        description="Rebuild search index from manifests. confirm='REINDEX'.",
        annotations=_WRITE,
    )
    @_safe
    def asset_reindex(confirm: str) -> dict[str, Any]:
        _require_confirm(confirm, "REINDEX")
        with CatalogService(rt.workspace) as svc:
            counts = svc.reindex()
        return {"ok": True, "writes_performed": True, **counts}
