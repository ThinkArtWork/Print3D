"""The MCP `instructions` string shown to clients at connect time."""

INSTRUCTIONS = """\
Print3D is a self-hosted bridge between MCP agents and the 3D-printing tools on
this machine: model -> check -> slice -> print.

Safety contract:
- Read-only: capabilities, system_status, job_status, model_show, model_measure,
  model_diff, model_validate, model_likeness, printability_check,
  orientation_plan, design_rules, recipe, route, and the listing actions of
  asset, slice and printer. They never write.
- Anything that writes files or calls a paid service needs the exact `confirm`
  string documented in its schema; a wrong string returns
  `confirmation_mismatch` and nothing is written.
- Print3D never sends arbitrary G-code: the configured slicer produces it and
  the upload is confirmed again.

Start with `capabilities`: it reports the CAD backend, image providers, Blender,
slicers and printers actually available on this host. Resources
(`print3d://printers`, `print3d://assets`, `print3d://jobs/{job_id}`,
`print3d://capabilities`) mirror the same state. `serve --tier core|standard|all`
narrows the surface (core = review, slice, print).

Before writing geometry, call `route`: it chooses a parametric script, a Blender
scene, a generated mesh or a hybrid from two signals — can the shape be stated
as a base solid plus named features, and is acceptance a measurement or a
resemblance — plus what this host can run. A shape that cannot be decomposed, or
whose acceptance is "looks like this photo", is not a build123d job.

1. Parametric: `model_write` stores a build123d script (confirm "WRITE <name>");
   `model_build` runs it sandboxed (confirm "BUILD <asset_id>") and returns
   geometry checks, a `print_gate`, and, when a spec exists, a `validation`
   report. Read the checks, fix the script, write a new revision.
2. Blender: `blender_scene(action="build", script=... or ops=[...],
   confirm="BLENDER <name>")` runs bpy headless, exports STL/GLB, repairs open
   geometry, renders views and records scene facts. `action="ops"` lists the
   verbs; `op="bevel"` returns one verb's keys and example. `action="attach"`
   reuses an open GUI. `spec=` adds an `evidence` block.
3. Image/mesh: `image(action="generate"|"import")`, then
   `generate(action="cloud"|"local")` as a job (poll `job_status`), then
   `mesh_fit` to repair, scale and seat the result. Multi-view `images=[front,
   left, back, right]` needs 2-4 views of the same object; a failed pre-flight
   means tell the user, do not force `verify_views=false`.
4. `recipe` returns reviewed starting scripts; the result's `engine` decides
   whether it goes to `model_write` or `blender_scene(action="build")`.
   `design_rules` returns sourced wall/overhang/hole values.

Before claiming a part is correct:
- Record dimensions with `model_write(spec=...)`, build, then re-measure with
  `model_validate`: pass/fail/needs_evidence per dimension. A successful build
  with a spec stores a validation checkpoint on the revision;
  `slice(require_checkpoint=True)` refuses a revision with no fresh one.
- For image-to-model, open the render and the reference, name three concrete
  differences, then edit. At most three rounds, then re-run `route` or ask.
  `model_preview` inlines only the iso view by default; pass `attach="all"` for a
  full visual check before delivery, and `attach="none"` when you only need paths.
- `model_likeness` is advisory IoU evidence; a low IoU is a geometry problem,
  not a slicing problem, and likeness is never a size check.
- `printability_check` covers walls, overhang and supports. `allow_open=True` is
  only for an intentional open surface; the default `print_gate` refuses it.
- `slice(action="plan")` previews settings, `slice(action="run")` slices,
  `send` uploads and starts the print, and `printer(action="status"|"cancel")`
  reads or stops the machine.
"""
