"""MCP tool annotations.

Hosts use ``readOnlyHint``/``destructiveHint``/``idempotentHint`` to decide
whether a call needs confirmation, whether it can be retried, and whether it
touches the outside world.  The hints live here instead of in one decorator per
registrar so one table stays reviewable; the registration policy wraps ``FastMCP.tool``
once, before the registrars run.

Only live tools belong in these tables.  A retired name (``tiers.LEGACY``) is
never registered, so keeping it here would be dead weight that also hides the
one thing worth noticing: a table and a registrar that disagree.  ``print3d
tools --check`` fails on either direction of that drift.
"""

from __future__ import annotations

import inspect
from typing import Any

from mcp.server.fastmcp import FastMCP

try:  # mcp < 1.10 may not expose tool annotations yet
    from mcp.types import ToolAnnotations
except ImportError:  # pragma: no cover - depends on the installed MCP SDK
    ToolAnnotations = None  # type: ignore[assignment]

READ_ONLY = frozenset(
    {
        "asset_detail",
        "asset_list",
        "asset_search",
        "capabilities",
        "design_rules",
        "job_status",
        "mesh_compare",
        "mesh_inspect",
        "model_assembly",
        "model_diff",
        "model_fit",
        "model_likeness",
        "model_measure",
        "model_preview",
        "model_show",
        "model_validate",
        "orientation_plan",
        "printability_check",
        "recipe",
        "route",
        "system_status",
    }
)

#: ``printer`` and ``send`` are separate from the write table because a print is
#: destructive, not merely a write: it cannot be undone by rebuilding.
DESTRUCTIVE = frozenset({"printer", "send"})

IDEMPOTENT = frozenset(
    {
        # Read-only calls and deterministic regenerations are safe to repeat.
        *READ_ONLY,
        "model_drawing",
        "model_report",
        "model_view",
        # send deduplicates by (printer, slice, gcode hash, flags) via locks.py.
        "send",
    }
)

OPEN_WORLD = frozenset(
    {
        "generate",
        "image",
        "printer",
        "send",
        "slice",
    }
)

#: Tools that write to the workspace or the outside world.  Every registered
#: tool must appear here or in READ_ONLY; an unknown name gets a conservative
#: non-read-only hint instead of silently advertising itself as safe.
_WRITE_TOOLS = frozenset(
    {
        "asset",
        "asset_reindex",
        "asset_rename",
        "asset_status",
        "asset_tag",
        "blender_scene",
        "generate",
        "image",
        "mesh_fit",
        "mesh_hole_resize",
        "mesh_repair",
        "model_build",
        "model_drawing",
        "model_report",
        "model_split",
        "model_view",
        "model_write",
        "slice",
    }
)


def hinted() -> frozenset[str]:
    """Names that receive an annotation; every registered tool must be here.

    ``IDEMPOTENT``/``OPEN_WORLD`` only modulate a hint, so a name that appears
    nowhere else is silently unclassified.  ``print3d tools --check`` and
    :mod:`print3d.tool_surface` fail on exactly that gap.
    """

    return READ_ONLY | DESTRUCTIVE | _WRITE_TOOLS


def known() -> frozenset[str]:
    """Every tool name any table in this module mentions, hints included."""

    return hinted() | IDEMPOTENT | OPEN_WORLD


def annotations_for(name: str) -> Any | None:
    if ToolAnnotations is None:
        return None
    if name in READ_ONLY:
        return ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=name in OPEN_WORLD,
        )
    if name in DESTRUCTIVE or name in _WRITE_TOOLS:
        return ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=name in DESTRUCTIVE,
            idempotentHint=name in IDEMPOTENT,
            openWorldHint=name in OPEN_WORLD,
        )
    return None


def install(server: FastMCP) -> None:
    """Wrap ``server.tool`` so every registration picks up its annotation."""

    original = server.tool
    if "annotations" not in inspect.signature(original).parameters:
        return

    def tool(*args: Any, **kwargs: Any) -> Any:
        name = kwargs.get("name")
        if isinstance(name, str) and "annotations" not in kwargs:
            hint = annotations_for(name)
            if hint is not None:
                kwargs["annotations"] = hint
        return original(*args, **kwargs)

    server.tool = tool  # type: ignore[method-assign]


__all__ = ["annotations_for", "hinted", "install", "known"]
