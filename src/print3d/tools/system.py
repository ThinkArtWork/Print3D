"""MCP tools: system."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..capabilities import build_capabilities, build_system_status
from ..runtime import Runtime


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="capabilities",
        description=(
            'CAD/render backends, image providers, slicers, printers, adapters.'
        ),
    )
    def capabilities() -> dict[str, Any]:
        return build_capabilities(rt.loaded, rt.secrets, rt.registry)

    @server.tool(
        name="system_status",
        description=(
            'version, platform, paths, config/secrets presence, job counters.'
        ),
    )
    def system_status() -> dict[str, Any]:
        return build_system_status(rt.loaded, rt.secrets, rt.workspace, rt.store, rt.registry)
