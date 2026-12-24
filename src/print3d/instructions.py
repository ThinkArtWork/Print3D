"""The MCP `instructions` string shown to clients at connect time.

Instructions are generated per tool tier so a ``core`` client is not told about
tools that its host never registered.  ``INSTRUCTIONS`` stays the historical
full (``all`` tier) text for callers that do not know a tier.
"""

from __future__ import annotations

from .tiers import normalise_tier

_HEADER = """\
Print3D: model -> check -> slice -> print. Start `capabilities`; call `route`
before geometry; pass record= to the named tool and next.arguments to it.
Read-only tools never write; writes/paid calls need the exact confirm string.
No arbitrary G-code.
"""

_CORE = """\
`model_write` (build123d: PARAMS mm, base z=0, build_part() returns one solid)
-> `model_build` -> fix; `model_measure`; record dimensions with spec= and
`model_validate`. `printability_check` gates printing: allow_open=True only for
an intentional open surface; print_gate. `slice(action="plan")` previews,
`slice(action="run")` slices, `send` starts, `printer(action="status"|"cancel")`
reads/stops. Poll `job_status(job_id, view="summary")` until terminal, then
`job_status(job_id)` once for the full result.
"""

_STANDARD = """\
`blender_scene(action="build", script=... or ops=[...])`; action="ops" lists
verbs, "attach" reuses a GUI. `image` registers pictures; `recipe` has
starters; `design_rules` has sourced limits. `model_likeness` is advisory IoU,
never a size check. `model_show`/`model_diff`/`model_report` inspect revisions.
"""

_ALL = """\
`generate` = cloud/local; `mesh_fit` scales and seats a STL/GLB/OBJ. 3MF:
`mesh_inspect`/`mesh_compare` read; `mesh_hole_resize`/`mesh_repair` write a
new out_path. Multi-view `images=[front,left,back,right]` must show one
object — never force verify_views=false.
`asset_search` finds assets across past conversations (full text over name,
prompt and tags); `asset_detail` returns full revision history and provenance.
Catalog writes (`asset_status`, `asset_tag`, `asset_rename`, `asset_reindex`)
follow the same confirm contract.
"""

_FULL = _HEADER + "\n" + _CORE + "\n" + _STANDARD + "\n" + _ALL


def instructions_for(tier: str | None = "all") -> str:
    """Return the connect-time instructions for one tool tier."""

    resolved = normalise_tier(tier)
    if resolved == "core":
        return _HEADER + "\n" + _CORE
    if resolved == "standard":
        return _HEADER + "\n" + _CORE + "\n" + _STANDARD
    return _FULL


INSTRUCTIONS = instructions_for("all")

__all__ = ["INSTRUCTIONS", "instructions_for"]
