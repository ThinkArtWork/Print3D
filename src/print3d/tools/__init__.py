"""Tool registrars, one module per tool family."""

from __future__ import annotations

import os
from collections.abc import Callable

from mcp.server.fastmcp import FastMCP

from ..runtime import Runtime
from ..tiers import LEGACY, allows, normalise_tier
from . import tool_hints
from .analysis import register as register_analysis
from .assembly import register as register_assembly
from .catalog import register as register_catalog
from .design import register as register_design
from .fit import register as register_fit
from .generating import register as register_generating
from .images import register as register_images
from .measurement import register as register_measurement
from .models import register as register_models
from .printers import register as register_printers
from .recipes import register as register_recipes
from .report import register as register_report
from .slicing import register as register_slicing
from .system import register as register_system
from .validation import register as register_validation

REGISTRARS = (
    register_system,
    register_images,
    register_models,
    register_generating,
    register_analysis,
    register_assembly,
    register_validation,
    register_measurement,
    register_fit,
    register_report,
    register_slicing,
    register_printers,
    register_recipes,
    register_catalog,
    register_design,
)


def _install_tier_filter(server: FastMCP, tier: str) -> None:
    """Wrap ``server.tool`` so excluded tools are never registered.

    Every registrar uses the explicit ``name=`` keyword, so filtering at
    decoration time keeps the prompt/resource surface untouched and avoids
    unregistering tools after the fact.
    """

    original = server.tool

    def filtered(*args: object, **kwargs: object) -> Callable:
        name = kwargs.get("name")
        if name is None and args and isinstance(args[0], str):
            name = args[0]
        if isinstance(name, str) and not allows(tier, name):

            def skip(fn: Callable) -> Callable:
                return fn

            return skip
        return original(*args, **kwargs)  # type: ignore[arg-type]

    server.tool = filtered  # type: ignore[method-assign]


def _hide_legacy(server: FastMCP, hidden: frozenset[str]) -> None:
    """Keep legacy tools callable but out of ``tools/list``.

    FastMCP binds ``list_tools`` inside ``__init__``, so the MCP handler must be
    re-registered as well as the instance attribute replaced.
    """

    original = server.list_tools

    async def listed() -> list:
        return [tool for tool in await original() if tool.name not in hidden]

    server.list_tools = listed  # type: ignore[method-assign]
    mcp_server = getattr(server, "_mcp_server", None)
    if mcp_server is not None:
        mcp_server.list_tools()(listed)


def _drop_legacy(server: FastMCP) -> None:
    """Remove the pre-0.4 tool names unless the compatibility opt-in is set."""
    if os.environ.get("PRINT3D_LEGACY_TOOLS") == "1":
        return
    manager = getattr(server, "_tool_manager", None)
    if manager is None:
        return
    for name in LEGACY:
        manager.remove_tool(name)


def register_all(server: FastMCP, rt: Runtime, *, tier: str = "all") -> str:
    """Register tools allowed by ``tier``; returns the normalised tier name."""

    resolved = normalise_tier(tier)
    server._print3d_tier = resolved  # type: ignore[attr-defined]
    tool_hints.install(server)
    if resolved != "all":
        _install_tier_filter(server, resolved)
    for register in REGISTRARS:
        register(server, rt)
    if resolved == "all":
        _hide_legacy(server, LEGACY)
        _drop_legacy(server)
    return resolved
