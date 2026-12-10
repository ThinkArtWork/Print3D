---
name: print3d-design
description: Design, measure, slice and print a functional part with the Print3D MCP server. Use when a request involves a bracket, enclosure, adapter, spacer, replacement part, tolerance, STL/STEP, OrcaSlicer/PrusaSlicer/BambuStudio, or a 3D printer.
---

# Print3D design skill

Use the Print3D MCP tools in this order. Do not skip measurement: a visually
plausible model is not a measured part.

## 1. Inspect the installation

Call `capabilities` and read:

- `cad`: whether build123d is available in the CAD interpreter;
- `slicers`: the configured target and whether its binary resolved;
- `printers`: adapters and loaded material slots;
- `sandbox`: what the script sandbox actually enforces on this platform.

If `cad.available` is false, the user needs `print3d[cad]`; call `system_status`
and report the fix rather than writing a script that cannot run.

## 2. Pick the modelling path

Call `route` before writing geometry. It reads two signals — can the shape be
stated as a base solid plus named features, and is the acceptance a measurement
or a resemblance — plus what this install can run, and returns the recommended
route with reasons, the alternatives that are not runnable and why, and whether
to ask the user. Pass its `record` as `route=` to `model_write` or
`blender_scene` so the revision carries the decision; `model_build` then reports
a `route_check` when the geometry stops matching it.

If `route` answers `fallback: true`, no route that could reproduce the reference
is runnable here. Do not quietly build the approximation: tell the user what
`unblock` asks for (a Blender install, a Tripo/Hunyuan key, a wider tier), keep
the reference image attached with `reference=`, and only write the parametric
approximation if the user accepts one — a fallback revision keeps reporting
`fallback_taken` on every build until the real route is used.

- Parametric (a base solid plus named features, a measured acceptance): write
  build123d yourself. Contract: `PARAMS` in millimetres, base on z=0, one
  watertight solid, `build_part()` returns it. This is the only route that can
  promise a size, a hole position or a fit.
- Blender (organic relief, a sculpted form, something you cannot decompose,
  but still an editable source): `blender_scene(action="build")`. Do not write a
  build123d script for a shape you would have to approximate badly.
- Generative mesh (a photographed or described object where resemblance is the
  acceptance): `generate(action="cloud")` then `mesh_fit`. Nothing is editable
  and nothing is dimensioned, so never use it for a part that must fit.
- Hybrid: parametric body from `model_write` plus the organic element from
  `blender_scene`, then `model_assembly` to check the join.
- Too big to print, or must assemble from pieces: `model_split` on the
  parametric revision. It backs every piece with its own asset, drills the
  dowel holes on both mating faces from the same base point and returns the
  assembly graph. Meshes cannot be split here; say so and keep them one piece
  or rebuild parametrically.
- Text plus a picture: the text carries the acceptance (fit, size, load), the
  picture carries the look. Call `route(acceptance="both", reference="image")`;
  a hybrid is expected. A picture with no stated acceptance must ask first:
  "should it look like it, or fit and work like it?" A photo is likeness
  evidence by default, never a dimension source.
- Common functional shape: `recipe(action="list")`, then
  `recipe(action="render")` with dimensions. Review the returned script and
  spec; do not treat defaults as requirements. A rendered recipe names its
  `engine`: `cad` scripts go to `model_write`, `blender` scripts go to
  `blender_scene(action="build")`.
- Input STEP: pass `input` to `model_build`; edit with build123d only after
  `model_show` documents the original.
- Mesh/image you were handed: `image(action="import")`, then `mesh_fit` or a
  Blender scene; keep the source mesh as provenance. Multi-view: pass
  `images=[front, left, back, right]` (front first, 2-4 views) to `generate`;
  the pre-flight `views_check` refuses unrelated pictures, so report that the
  images do not meet the requirement instead of forcing `verify_views=false`.
  The local routes take the same `images=` list on `model_write` and
  `blender_scene(action="build")`, but the pictures are evidence only: they are
  stored on the revision (and shown as scene empties in Blender), never used to
  derive geometry; `model_likeness` then compares every stored view on its own.
- Do not keep patching the wrong route: if two consecutive revisions of one
  asset fail the same check, or the spec has no dimensions to validate, call
  `route` again and change the route instead of the script.

## 3. State what "correct" means before building

Call `model_write` with a spec v2:

```json
{
  "schema_version": 2,
  "profile": "functional",
  "dimensions": [
    {"id": "length", "measure": "bbox_x", "nominal_mm": 60, "tolerance_mm": 0.2}
  ],
  "features": [
    {"id": "bore", "type": "hole", "diameter_mm": 8, "count": 1,
     "position_mm": [0, 0], "position_tolerance_mm": 0.3, "tolerance_mm": 0.15},
    {"id": "wall", "type": "wall", "min_mm": 2.0, "tolerance_mm": 0.2}
  ]
}
```

Only `measured` and `user` sources can block; `assumed`/`listing` values are
advisory. Holes need a STEP file for exact measurement; without one, Print3D
falls back to Z-axis STL sections and says so.

## 4. Build and look

`model_build` -> read the real geometry checks -> `model_preview`. Compare the
preview with the requirement, not with the script. Then `model_measure` and
`model_validate`; fix one thing at a time and rebuild.

For an image-to-model request, look at the pictures before changing anything:
`model_preview(quality="render")`, open the views and the reference with the
host's vision, and name at least three concrete differences (proportions,
feature placement, symmetry, orientation, missing parts). At most three rounds;
a difference that survives two rounds means re-run `route` or ask the user.
Then quantify with `model_likeness` (it derives a mask from the reference when
you do not pass one). A low IoU is a reason to change the geometry, not to
slice.

## 5. Check printability and slice

On an organic route (`concept`, `organic_reference`, `photo_replica_planar`)
report `mean_iou` (or the declared view's `iou`) before slicing; `model_report`
records it. Resemblance is the acceptance there, so an unmeasured likeness is
an unfinished task.

`printability_check` with the target -> `slice(action="plan")`. A slice plan is
a dry run: it reports the resolved profiles, warnings and bed fit. Only call
`slice(action="run")` after `ready=true` and after the user agrees to spend the
time.

## 6. Print safely

`send` requires the exact confirm string `PRINT <printer> <slice>`. It locks the
printer, deduplicates the same G-code, rechecks that the printer is idle and
refuses a model mismatch. A physical print is the user's decision: ask before
starting, and never claim a print succeeded without `printer(action="status")`
or a photo.

## Failure rules

- One change per revision; append with `asset_id`, do not overwrite history.
- If a measurement is missing, report `needs_evidence`; do not invent a value.
- If the slicer or printer is unavailable, stop at the last verified step and
  say exactly what is missing.
- Do not run arbitrary shell commands or fetch models from untrusted URLs.
