"""MCP tool annotations.

Hosts use ``readOnlyHint``/``destructiveHint``/``idempotentHint`` to decide
whether a call needs confirmation, whether it can be retried, and whether it
touches the outside world.  The hints live here instead of in 32 decorators so
one table stays reviewable; ``install`` wraps ``FastMCP.tool`` once, before the
registrars run.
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
        "asset_list",
        "capabilities",
        "design_rules",
        "job_status",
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
        "printer_list",
        "printer_probe_slots",
        "printer_status",
        "recipe_list",
        "recipe_render",
        "slice_capabilities",
        "slice_inspect",
        "slice_plan",
        "system_status",
    }
)

DESTRUCTIVE = frozenset(
    {
        "printer",
        "printer_cancel",
        "printer_remove",
        "printer_save",
        "send",
    }
)

IDEMPOTENT = frozenset(
    {
        # Read-only calls and deterministic regenerations are safe to repeat.
        *READ_ONLY,
        "asset_export",
        "model_drawing",
        "model_report",
        "model_view",
        "printer_save",
        # send deduplicates by (printer, slice, gcode hash, flags) via locks.py.
        "send",
    }
)

OPEN_WORLD = frozenset(
    {
        "blender_run",
        "generate",
        "generate_cloud",
        "generate_local",
        "image",
        "image_generate",
        "printer",
        "printer_cancel",
        "printer_probe_slots",
        "printer_remove",
        "printer_save",
        "printer_status",
        "send",
        "slice",
        "slice_run",
    }
)

# Every registered tool must be classified; an unknown name gets a conservative
# non-read-only hint instead of silently advertising itself as safe.
_WRITE_TOOLS = frozenset(
    {
        "asset",
        "asset_export",
        "blender_scene",
        "blender_run",
        "generate",
        "generate_cloud",
        "generate_local",
        "image",
        "image_generate",
        "mesh_fit",
        "model_build",
        "model_drawing",
        "model_report",
        "model_view",
        "model_write",
        "reference_import",
        "slice",
        "slice_run",
    }
)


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


__all__ = ["annotations_for", "install"]
