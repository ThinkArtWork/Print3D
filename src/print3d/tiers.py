"""Tool exposure tiers.

An agent host pays for every tool it has to read: the full surface is useful
for a power user and noisy for a first run.  Three tiers keep the default
behaviour (``all``) and let a host or a user narrow it:

``core``
    The design -> build -> measure -> slice -> print loop.
``standard``
    Core plus inspection, revision history, previews, generation and recipes.
``all``
    Everything, including mesh fitting.  This is the historical default.

Families that used to be one tool per action now share a single entry point
(``printer``, ``slice``, ``asset``, ``recipe``, ``image``, ``generate``,
``blender_scene``).  The old names stay registered in the ``all`` tier so
existing callers keep working, but they are hidden from ``tools/list`` to
keep the prompt surface small.
"""

from __future__ import annotations

import os

TIERS: tuple[str, ...] = ("core", "standard", "all")
DEFAULT_TIER = "all"
ENV_TIER = "PRINT3D_TOOL_TIER"

CORE: frozenset[str] = frozenset(
    {
        "capabilities",
        "system_status",
        "model_write",
        "model_build",
        "model_preview",
        "model_show",
        "model_validate",
        "model_measure",
        "printability_check",
        "slice",
        "printer",
        "send",
    }
)

STANDARD: frozenset[str] = CORE | {
    "asset",
    "blender_scene",
    "design_rules",
    "image",
    "job_status",
    "model_assembly",
    "model_diff",
    "model_fit",
    "model_drawing",
    "model_likeness",
    "model_report",
    "model_view",
    "orientation_plan",
    "recipe",
}

ALL: frozenset[str] = STANDARD | {
    "generate",
    "mesh_fit",
}

# Registered (all tier) and callable by name, but never listed.  Delete an
# entry together with the deprecated tool it names.
LEGACY: frozenset[str] = frozenset(
    {
        "asset_export",
        "asset_list",
        "blender_run",
        "generate_cloud",
        "generate_local",
        "image_generate",
        "printer_cancel",
        "printer_list",
        "printer_probe_slots",
        "printer_remove",
        "printer_save",
        "printer_status",
        "recipe_list",
        "recipe_render",
        "reference_import",
        "slice_capabilities",
        "slice_inspect",
        "slice_plan",
        "slice_run",
    }
)

_TIER_TOOLS = {"core": CORE, "standard": STANDARD, "all": ALL}


def normalise_tier(value: str | None) -> str:
    """Return a valid tier name, falling back to the environment/default."""

    raw = (value or "").strip().lower()
    if not raw:
        raw = os.environ.get(ENV_TIER, "").strip().lower()
    raw = raw or DEFAULT_TIER
    if raw not in TIERS:
        from .errors import InvalidArgument

        raise InvalidArgument(
            f"unknown tool tier {raw!r}",
            hint=f"Use one of: {', '.join(TIERS)}.",
            details={"tier": raw, "allowed": list(TIERS)},
        )
    return raw


def allows(tier: str, tool_name: str) -> bool:
    """Whether ``tool_name`` is exposed by ``tier``.

    Unknown names are allowed only in ``all`` so a newly added tool is never
    silently dropped from a filtered tier without an explicit update here.
    """

    tier = normalise_tier(tier)
    return tool_name in _TIER_TOOLS[tier] if tier != "all" else True


def tools_for(tier: str) -> frozenset[str]:
    return ALL if normalise_tier(tier) == "all" else _TIER_TOOLS[normalise_tier(tier)]


__all__ = [
    "ALL",
    "CORE",
    "DEFAULT_TIER",
    "ENV_TIER",
    "LEGACY",
    "STANDARD",
    "TIERS",
    "allows",
    "normalise_tier",
    "tools_for",
]
