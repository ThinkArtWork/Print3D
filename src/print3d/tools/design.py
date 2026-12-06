"""MCP tool: design rules with provenance."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..design_rules import PROCESSES, rules_for
from ..errors import InvalidArgument
from ..runtime import Runtime, tool_error


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="design_rules",
        description=(
            "Read manufacturer design limits for FDM or resin printing (minimum "
            "wall, overhang, clearance, holes, ...). Every rule returned by default "
            "has a published source URL; conservative internal defaults are withheld "
            "unless include_defaults=true. Read-only."
        ),
    )
    def design_rules(process: str = "fdm", include_defaults: bool = False) -> dict[str, Any]:
        try:
            payload = rules_for(process, include_defaults=include_defaults)
        except ValueError as exc:
            return tool_error(
                InvalidArgument(
                    str(exc),
                    hint=f"Use process={' or '.join(PROCESSES)}.",
                )
            )
        return {"ok": True, "writes_performed": False, **payload, "retrieved": "2026-12-06"}
