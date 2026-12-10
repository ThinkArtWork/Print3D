"""MCP tool: choose the modelling route before writing geometry."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..capabilities import build_capabilities
from ..errors import InvalidArgument, Print3DError
from ..routing import ACCEPTANCE, REFERENCES, ROUTES, SCHEMA, decide
from ..runtime import Runtime, tool_error


def availability(rt: Runtime) -> dict[str, Any]:
    """What this install can actually run, plus the tier it was started with."""

    caps = build_capabilities(rt.loaded, rt.secrets, rt.registry)
    return {
        "cad": bool(caps["cad"]["available"]),
        "blender": bool(caps["render"]["available"]),
        "cloud": list(caps["providers"].get("usable") or []),
        "tier": str(getattr(rt, "tier", "all")),
    }


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="route",
        description=(
            "Choose the modelling route before writing geometry: parametric build123d, "
            "a Blender scene, a generative mesh (Tripo / Hunyuan 3D / local), fitting an "
            "existing mesh, editing an imported STEP, or a hybrid. Decides from two "
            "signals — can the shape be stated as a base solid plus named features, and "
            "is the acceptance a measurement or a resemblance — plus what this install "
            "can run. Returns the recommendation with reasons, which alternatives are "
            "not runnable and what is missing, whether to ask the user first, the next "
            "call, and a record to pass as route= on model_write/blender_scene. Read-only: "
            "builds nothing and writes nothing."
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
        except Print3DError as exc:
            return tool_error(exc)
        return {
            "ok": True,
            "writes_performed": False,
            "read_only": True,
            "schema": SCHEMA,
            "routes": list(ROUTES),
            **payload,
        }
