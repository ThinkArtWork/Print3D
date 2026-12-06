"""Tool registrars, one module per tool family."""

from __future__ import annotations

from collections.abc import Callable

from mcp.server.fastmcp import FastMCP

from ..runtime import Runtime
from ..tiers import LEGACY, allows, normalise_tier
from . import tool_hints
from .analysis import register as register_analysis
from .assembly import register as register_assembly
from .catalog import register as register_catalog
from .common import tool_errors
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


def _register(server: FastMCP, rt: Runtime) -> None:
    """Run the registrars while refusing the pre-0.4.0 tool names.

    The functions stay in the code (the grouped tools call them), but they are
    no longer MCP tools: not listed, not callable.
    """

    original = server.tool

    def filtered(*args: object, **kwargs: object) -> object:
        name = kwargs.get("name") or ""
        if name in LEGACY:
            return lambda fn: fn
        return original(*args, **kwargs)

    server.tool = filtered  # type: ignore[method-assign]
    try:
        for register in REGISTRARS:
            register(server, rt)
    finally:
        server.tool = original  # type: ignore[method-assign]


def register_all(server: FastMCP, rt: Runtime, *, tier: str = "all") -> str:
    """Register tools allowed by ``tier``; returns the normalised tier name."""

    resolved = normalise_tier(tier)
    server._print3d_tier = resolved  # type: ignore[attr-defined]
    tool_hints.install(server)
    if resolved != "all":
        _install_tier_filter(server, resolved)
    _register(server, rt)
    manager = getattr(server, "_tool_manager", None)
    if manager is not None:
        for tool in manager._tools.values():
            tool.fn = tool_errors(tool.fn)
    return resolved
