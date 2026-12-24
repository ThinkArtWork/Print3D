"""MCP tools: the asset hub — search, detail, controlled edits and reindex.

Reads go through :class:`~print3d.catalog_service.CatalogService` (the SQLite
index); controlled writes go through the service's manifest-first path, so
``asset.json`` stays the source of truth.  Each handler opens a short-lived
service — the same per-call pattern ``AssetStore._sync_catalog`` uses — and
closes it again.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import AssetStore, validate_asset_id
from ..catalog_service import CatalogService
from ..errors import ConfirmationMismatch, InvalidArgument, Print3DError
from ..runtime import Runtime, tool_error


def _require_confirm(confirm: str, expected: str) -> None:
    """Exact-match gate for write tools (same pattern as ``asset_export``)."""

    if confirm != expected:
        raise ConfirmationMismatch(
            f"confirm must be exactly {expected!r}",
            details={"expected": expected},
        )


def _list_item(item: dict[str, Any]) -> dict[str, Any]:
    """Map a search item onto the legacy ``asset_list`` item shape."""

    return {
        "asset_id": item["id"],
        "name": item["name"],
        "status": item["status"],
        "tags": item["tags"],
        "revisions": item["revisions"],
        "latest_revision": item["latest_revision"],
        "updated_at": item["updated_at"],
    }


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="asset_list",
        description=(
            "List generated model assets with revision counts. Optional tags/status "
            "filters and cursor pagination (pass next_cursor back verbatim); a plain "
            "call keeps the legacy shape. Read-only."
        ),
    )
    def asset_list(
        limit: int = 20,
        tags: list[str] | None = None,
        status: str = "",
        cursor: str | None = None,
    ) -> dict[str, Any]:
        try:
            if not 1 <= int(limit) <= 200:
                raise InvalidArgument("limit must be between 1 and 200")
            if not tags and not status and cursor is None:
                # Legacy path: old callers keep the exact previous result.
                return {
                    "ok": True,
                    "writes_performed": False,
                    "assets": AssetStore(rt.workspace).list(limit=int(limit)),
                }
            with CatalogService(rt.workspace) as svc:
                page = svc.search(
                    "",
                    tags=tags,
                    status=status or None,
                    limit=int(limit),
                    cursor=cursor,
                )
            payload: dict[str, Any] = {
                "ok": True,
                "writes_performed": False,
                "assets": [_list_item(item) for item in page["items"]],
            }
            if "next_cursor" in page:
                payload["next_cursor"] = page["next_cursor"]
            return payload
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="asset_search",
        description=(
            "Find assets scattered across old conversations again: full-text search "
            "over prompts, names and tags (Chinese/English), with tag/status filters, "
            "sorting and cursor pagination. Read-only."
        ),
    )
    def asset_search(
        query: str = "",
        tags: list[str] | None = None,
        status: str = "",
        sort: str = "updated_desc",
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        try:
            with CatalogService(rt.workspace) as svc:
                page = svc.search(
                    query,
                    tags=tags,
                    status=status or None,
                    sort=sort,
                    limit=int(limit),
                    cursor=cursor,
                )
            return {"ok": True, "writes_performed": False, **page}
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="asset_detail",
        description=(
            "One asset's full record: entity, every revision (prompts, checks, "
            "artifacts) and the provenance timeline, oldest first. Read-only."
        ),
    )
    def asset_detail(asset_id: str) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            with CatalogService(rt.workspace) as svc:
                data = svc.detail(asset_id)
            entity = data["entity"]
            if entity.get("path"):
                entity["path"] = rt.workspace.rel(entity["path"])
            return {"ok": True, "writes_performed": False, "asset_id": asset_id, **data}
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="asset_status",
        description=(
            "Set an asset's status: 'active', 'archived' or 'trashed'. WRITES the "
            "manifest: confirm must be exactly 'STATUS <asset_id> <status>'."
        ),
    )
    def asset_status(asset_id: str, status: str, confirm: str) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            _require_confirm(confirm, f"STATUS {asset_id} {status}")
            with CatalogService(rt.workspace) as svc:
                result = svc.set_status(asset_id, status)
            return {
                "ok": True,
                "writes_performed": True,
                "asset_id": result["id"],
                "updated_at": result["updated_at"],
                "status": result["status"],
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="asset_tag",
        description=(
            "Replace an asset's tag list (controlled vocabulary, duplicates removed; "
            "an empty list clears the tags). WRITES the manifest: confirm must be "
            "exactly 'TAG <asset_id> <comma-joined tags>' — omit the tag part to clear."
        ),
    )
    def asset_tag(asset_id: str, tags: list[str], confirm: str) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
                raise InvalidArgument(
                    "tags must be a list of strings",
                    hint='Pass tags=["灯具"], not tags="灯具".',
                )
            expected = f"TAG {asset_id} {','.join(tags)}" if tags else f"TAG {asset_id}"
            _require_confirm(confirm, expected)
            with CatalogService(rt.workspace) as svc:
                result = svc.set_tags(asset_id, tags)
            return {
                "ok": True,
                "writes_performed": True,
                "asset_id": result["id"],
                "updated_at": result["updated_at"],
                "tags": result["tags"],
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="asset_rename",
        description=(
            "Rename an asset (2-41 chars of lowercase letters, digits, '-' or '_'). "
            "WRITES the manifest: confirm must be exactly "
            "'RENAME <asset_id> <new_name>'."
        ),
    )
    def asset_rename(asset_id: str, new_name: str, confirm: str) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            _require_confirm(confirm, f"RENAME {asset_id} {new_name}")
            with CatalogService(rt.workspace) as svc:
                result = svc.rename(asset_id, new_name)
            return {
                "ok": True,
                "writes_performed": True,
                "asset_id": result["id"],
                "updated_at": result["updated_at"],
                "name": result["name"],
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="asset_reindex",
        description=(
            "Rebuild the search index from the manifests on disk — maintenance after "
            "manual file edits or a lost catalog sync. WRITES catalog.db: confirm must "
            "be exactly 'REINDEX'."
        ),
    )
    def asset_reindex(confirm: str) -> dict[str, Any]:
        try:
            _require_confirm(confirm, "REINDEX")
            with CatalogService(rt.workspace) as svc:
                counts = svc.reindex()
            return {
                "ok": True,
                "writes_performed": True,
                "indexed": counts["indexed"],
                "skipped": counts["skipped"],
            }
        except Print3DError as exc:
            return tool_error(exc)