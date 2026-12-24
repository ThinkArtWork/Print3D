"""Tool registrars, one module per tool family."""

from __future__ import annotations

import inspect
from collections.abc import Callable

from mcp.server.fastmcp import FastMCP

from ..runtime import Runtime
from ..tiers import LEGACY, allows, normalise_tier
from . import tool_hints
from .analysis import register as register_analysis
from .assembly import register as register_assembly
from .assets_hub import register as register_assets_hub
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
from .routing import register as register_routing
from .slicing import register as register_slicing
from .split import register as register_split
from .system import register as register_system
from .threemf import register as register_threemf
from .validation import register as register_validation

REGISTRARS = (
    register_system,
    register_images,
    register_routing,
    register_models,
    register_generating,
    register_analysis,
    register_assembly,
    register_split,
    register_validation,
    register_threemf,
    register_measurement,
    register_fit,
    register_report,
    register_slicing,
    register_printers,
    register_recipes,
    register_catalog,
    register_design,
    register_assets_hub,

)


class _ToolRegistrationPolicy:
    """Install one decorator wrapper for legacy filtering, tiers and annotations.

    The wrapper is restored in ``__exit__``; repeated ``register_all`` calls
    therefore never stack decorators on ``server.tool``.  Every registrar uses
    the explicit ``name=`` keyword, so filtering at decoration time keeps the
    prompt/resource surface untouched.
    """

    def __init__(self, server: FastMCP, tier: str) -> None:
        self.server = server
        self.tier = tier
        self._original = server.tool
        self._supports_annotations = "annotations" in inspect.signature(self._original).parameters
        self._supports_structured_output = (
            "structured_output" in inspect.signature(self._original).parameters
        )

    def __enter__(self) -> _ToolRegistrationPolicy:
        self.server.tool = self._dispatch  # type: ignore[method-assign]
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.tool = self._original  # type: ignore[method-assign]

    def _dispatch(self, *args: object, **kwargs: object) -> Callable:
        name = kwargs.get("name")
        if name is None and args and isinstance(args[0], str):
            name = args[0]
        if isinstance(name, str) and name in LEGACY:
            return lambda fn: fn
        if isinstance(name, str) and not allows(self.tier, name):
            return lambda fn: fn
        if self._supports_annotations and isinstance(name, str) and "annotations" not in kwargs:
            hint = tool_hints.annotations_for(name)
            if hint is not None:
                kwargs["annotations"] = hint
        if self._supports_structured_output and "structured_output" not in kwargs:
            # Tool payloads are JSON text blocks; the duplicate structured copy
            # doubles the response wire size without adding information.
            kwargs["structured_output"] = False
        return self._original(*args, **kwargs)  # type: ignore[arg-type]


def register_all(server: FastMCP, rt: Runtime, *, tier: str = "all") -> str:
    """Register tools allowed by ``tier``; returns the normalised tier name."""

    resolved = normalise_tier(tier)
    server._print3d_tier = resolved  # type: ignore[attr-defined]
    with _ToolRegistrationPolicy(server, resolved):
        for register in REGISTRARS:
            register(server, rt)
    manager = getattr(server, "_tool_manager", None)
    if manager is not None:
        for tool in manager._tools.values():
            if getattr(tool.fn, "_print3d_tool_errors", False):
                continue
            wrapped = tool_errors(tool.fn)
            wrapped._print3d_tool_errors = True  # type: ignore[attr-defined]
            tool.fn = wrapped
    return resolved
