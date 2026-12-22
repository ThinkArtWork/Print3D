"""MCP tool: choose the modelling route before writing geometry."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..capabilities import probe_readiness
from ..errors import InvalidArgument
from ..probe import probe_snapshot
from ..routing import ACCEPTANCE, REFERENCES, ROUTES, SCHEMA, decide
from ..runtime import Runtime, tool_error
from .common import tool_payload


def availability(rt: Runtime, *, refresh: bool = False) -> dict[str, Any]:
    """What this install can actually run, plus the tier it was started with.

    Reads the same probe snapshot as ``capabilities`` and ``doctor``: one CAD
    probe and one Blender version probe serve all three entry points.  Pass
    ``refresh=True`` to re-probe immediately instead of waiting for the TTL.
    """

    registry = getattr(rt, "registry", None)
    snapshot = probe_snapshot(rt.loaded, registry, refresh=refresh) if registry is not None else None
    readiness = probe_readiness(
        rt.loaded,
        rt.secrets,
        registry=registry,
        snapshot=snapshot,
        refresh=refresh if snapshot is None else False,
    )
    rows = snapshot.engines if snapshot is not None else []
    available = [item for item in rows if item["available"]]
    return {
        "cad": readiness["cad"],
        "blender": readiness["blender"],
        "cloud": list(readiness["cloud"]),
        "tier": str(getattr(rt, "tier", "all")),
        "engines": [item["name"] for item in available],
        "step_input": [item["name"] for item in available if item.get("step_input")],
        "parametric": [item["name"] for item in available if item.get("parametric")],
    }


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="route",
        description=(
            'Read-only pick before geometry -> reasons, alternatives, next call; record= for model_write/blender_scene; next.arguments carries engine=.'
        ),
    )
    def route(
        acceptance: str = "",
        decomposable: bool | None = None,
        reference: str = "none",
        editable: bool = False,
        size_known: bool = False,
        requirement: str = "",
        refresh: bool = False,
    ) -> dict[str, Any]:
        try:
            payload = decide(
                acceptance=acceptance,
                decomposable=decomposable,
                reference=reference,
                editable=editable,
                size_known=size_known,
                availability=availability(rt, refresh=refresh),
                requirement=requirement,
            )
        except ValueError as exc:
            return tool_error(
                InvalidArgument(
                    str(exc),
                    hint=(
                        f"acceptance: {', '.join(ACCEPTANCE)} or blank; "
                        f"reference: {', '.join(REFERENCES)}; decomposable: true, false or null."
                    ),
                )
            )
        return tool_payload(read_only=True, schema=SCHEMA, routes=list(ROUTES), **payload)
