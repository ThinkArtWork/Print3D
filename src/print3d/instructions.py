"""The MCP `instructions` string shown to clients at connect time."""

INSTRUCTIONS = """\
Print3D bridges MCP agents to this machine's 3D printing: model -> check ->
slice -> print.

Safety:
- Read-only: capabilities, system_status, job_status, model_show, model_measure,
  model_diff, model_validate, model_likeness, printability_check,
  orientation_plan, design_rules, recipe, route, and list/probe actions of
  asset, slice, printer.
- Writing calls and paid services need the exact `confirm` string in their
  schema; a wrong one returns `confirmation_mismatch` and writes nothing.
- No arbitrary G-code: the configured slicer produces it and the upload is
  confirmed again.

Start with `capabilities` (backends, slicers, printers; print3d:// mirrors it);
`serve --tier core|standard|all` narrows the surface. Call `route` before
geometry: it picks parametric, Blender, mesh or hybrid from the shape,
acceptance (measurement vs resemblance) and host.

1. Parametric: `model_write` (confirm "WRITE <name>") stores a modelling-engine
   script (engine= picks one for a new asset; new assets default to build123d;
   existing assets keep their kind; capabilities.engines lists them);
   `model_build` (confirm "BUILD <asset_id>") returns checks, `print_gate` and
   spec validation; fix and write a new revision.
2. Blender: `blender_scene(action="build", script=... or ops=[...],
   confirm="BLENDER <name>")` runs bpy headless, exports STL/GLB, renders;
   `action="ops"` lists verbs, `action="attach"` reuses an open GUI.
3. Image/mesh: `image` -> `generate` -> `job_status` -> `mesh_fit`; multi-view
   `images=[front,left,back,right]` must show one object, never force
   `verify_views=false`.
4. `recipe` gives engine-tagged starters (cad -> `model_write`, blender ->
   `blender_scene`); `design_rules` has sourced limits.

Record dimensions with `model_write(spec=...)`, build, then trust
`model_validate` (pass/fail/needs_evidence per dimension; stores the checkpoint
`slice(require_checkpoint=True)` needs). For image work open the render and the
reference, name three differences, edit; three rounds max, then re-run `route`
or ask. `model_likeness` is advisory IoU evidence, never a size check.
`printability_check` covers walls/overhang/supports; `allow_open=True` only for
an intentional open surface (the default `print_gate` refuses it).
`slice(action="plan")` previews, `slice(action="run")` slices, `send`
uploads/starts, `printer(action="status"|"cancel")` reads/stops.
"""
