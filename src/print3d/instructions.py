"""The MCP `instructions` string shown to clients at connect time."""

INSTRUCTIONS = """\
Print3D is a self-hosted bridge between MCP agents and the 3D-printing tools on
this machine: model -> check -> slice -> print.

Safety contract:
- Read-only calls (capabilities, system_status, job_status, model_show,
  model_measure, model_diff, model_validate, model_likeness, printability_check,
  orientation_plan, design_rules, recipe, asset(action="list"),
  slice(action="capabilities"|"inspect"), printer(action="list"|"status"|
  "probe_slots")) never write.
- Calls that write files or talk to a paid service require the exact `confirm`
  string documented in their schema. A wrong string returns
  `confirmation_mismatch` and nothing is written.
- Print3D never sends arbitrary G-code to a printer; G-code is produced by the
  configured slicer and confirmed again before upload.

Start with `capabilities`: it reports CAD backends, image providers, Blender,
slicers and printers actually available on this host. Read-only resources
(`print3d://printers`, `print3d://assets`, `print3d://jobs/{job_id}`,
`print3d://capabilities`) and the prompts `design_part`, `review_print`,
`repair_print`, `choose_recipe` describe the same workflow. Use
`serve --tier core|standard|all` to narrow the surface (core = review the
model, slice, print).

Modelling, all stored as versioned assets. Before writing geometry call `route`:
it chooses between a parametric script, a Blender scene, a generative mesh and a
hybrid from two signals — can the shape be stated as a base solid plus named
features, and is the acceptance a measurement or a resemblance — plus what this
host can run. A shape that cannot be decomposed, or whose acceptance is "looks
like this photo", is not a build123d job.

1. Parametric: `model_write` stores a build123d script (confirm "WRITE <name>");
   `model_build` executes it in a sandbox (confirm "BUILD <asset_id>") and
   returns geometry checks, a `print_gate`, and, when a spec exists, a
   `validation` report plus a `route_check` when the recorded route disagrees
   with the geometry. Read the checks, fix the script, write a new revision.
2. Blender: `blender_scene(action="build", script=..., confirm="BLENDER <name>")`
   runs bpy in a background process, exports STL/GLB, repairs open geometry,
   renders four Cycles views and records scene facts. Instead of `script=` you
   may pass `ops=[{"op": ...}, ...]` for a reviewed operation program;
   `blender_scene(action="ops")` lists every verb, its keys and an example.
   Pass `spec=` to get an `evidence` block (geometry, dimensions,
   printability). `action="inspect"`,
   `"rollback"` and optional `"attach"` (an already-open GUI with the Print3D
   Bridge addon) reuse the same asset.
3. Image/generated meshes: `image(action="generate"|"import")` stores a concept
   image; `generate(action="cloud"|"local")` runs Tripo/Hunyuan or a local
   generator as a job, then poll `job_status`. Multi-view: `images=[front,
   left, back, right]` (front first, 2-4 views) for Tripo/Hunyuan; a pre-flight
   check refuses pictures that are not the same object, so tell the user the
   images do not meet the requirement instead of forcing `verify_views=false`.
   `mesh_fit` repairs, scales and seats an STL/GLB/OBJ to an exact size and
   returns an `accuracy` block.
4. `recipe` returns reviewed starting scripts (bracket, spacer, enclosure,
   adapter bushing, calibration block — build123d; knob, cable clip, rounded
   tray — Blender); the result names its `engine`, which decides whether the
   script goes to `model_write` or `blender_scene(action="build")`.
   `design_rules` returns sourced
   minimum-wall/overhang/hole values (only rules with a source by default).

Before claiming a part is correct:
- `model_write(spec=...)` records named dimensions and features; `model_validate`
  re-measures the STL and reports pass/fail/needs_evidence per dimension.
- For an image-to-model request, look before you change: open the render and
  the reference, name three concrete differences, then edit. At most three
  rounds, then re-run `route` or ask. A low IoU is a geometry problem, not a
  slicing problem.
- `model_likeness` compares a declared view with a reference mask (IoU +
  overlay). Without a mask it derives one from the revision's reference image;
  a revision that carries several views (model_write/blender_scene images=) is
  compared view by view automatically.
  Pass one mask per view with `masks={"front": ..., "top": ...}` to get
  `views[]`, `mean_iou` and `worst_view`. On an organic route, report
  `mean_iou` before slicing; it is advisory and never blocks by itself.
- `printability_check` reports watertightness, thin walls, overhangs and a
  score; `orientation_plan` ranks build orientations.
- `model_measure` reports wall thickness (with confidence) and STEP hole
  positions; without STEP it falls back to Z-axis STL sections and says so.
  If the evidence cannot answer the question (side holes, fit, threads), say so
  and use a coupon or a physical check.
- `model_fit` compares two revisions (clearance/interference/hole-shaft);
  `model_assembly` checks 2-6 parts pairwise (contact/interference/clear);
  `model_split` cuts a parametric revision into assembly pieces (own asset
  each, matched dowel holes, assembly graph) — meshes cannot be split;
  `model_report` writes a self-contained HTML record.

Every successful build also writes `viewer.html` next to `model.stl` and
returns `viewer_file`; when the host shows file cards, point the user at that
file instead of describing the model in prose. `model_preview` renders the STL
back as an image (`quality="render"` uses Blender when installed) and
`model_view` rebuilds the interactive viewer.

Slicing and printing:
- `slice(action="plan")` is a read-only dry run that returns the exact confirm
  string, resolved presets and geometry checks. `slice(action="run")` produces
  G-code asynchronously (confirm "SLICE <asset_id> <target>"); poll
  `job_status`, then `slice(action="inspect")`.
- Both are watertight-gated by default: an open mesh returns `not_printable`.
  `allow_open=True` exists only for deliberately open surfaces.
- `send` uploads a successful slice and starts the print (confirm
  "PRINT <printer_id> <slice_id>"); `printer(action="status"|"cancel")` covers
  live state, `printer(action="save"|"remove")` manages configured printers.
- Targets may use OrcaSlicer, PrusaSlicer or Bambu Studio; the adapter follows
  the target's `slicer` field.
"""
