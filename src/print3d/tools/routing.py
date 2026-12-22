"""MCP tool: choose the modelling route before writing geometry."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..capabilities import probe_engines, probe_readiness
from ..errors import InvalidArgument
from ..routing import ACCEPTANCE, REFERENCES, ROUTES, SCHEMA, decide
from ..runtime import Runtime, tool_error
from .common import tool_payload


def availability(rt: Runtime) -> dict[str, Any]:
    """What this install can actually run, plus the tier it was started with.

    Same values as the corresponding ``build_capabilities`` fields, but the
    expensive CAD/Blender probes are cached by ``probe_readiness`` so a route
    call is cheap after the first one.
    """

    readiness = probe_readiness(rt.loaded, rt.secrets)
    registry = getattr(rt, "registry", None)
    rows = probe_engines(rt.loaded, registry) if registry is not None else []
    available = [item for item in rows if item["available"]]
    return {
        "cad": readiness["cad"],
        "blender": readiness["blender"],
        "cloud": list(readiness["cloud"]),
        "tier": str(getattr(rt, "tier", "all")),
        "engines": [item["name"] for item in available],
        "step_input": [item["name"] for item in available if item.get("step_input")],
    }


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="route",
        description=(
            "Read-only route pick before geometry: parametric, Blender, generative mesh, mesh"
            " fit, STEP edit or hybrid, from decomposability, acceptance and host support."
            " Returns reasons, unrunnable alternatives, next call and a record for"
            " model_write/blender_scene."
        ),
    )
    def route(
        acceptance: str = "",
        decomposable: bool | None = None,
        reference: str = "none",
        editable: bool = False,
        size_known: bool = False,
        requirement: str = "",
    ) -> dict[str, Any]:
        try:
            payload = decide(
                acceptance=acceptance,
                decomposable=decomposable,
                reference=reference,
                editable=editable,
                size_known=size_known,
                availability=availability(rt),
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
