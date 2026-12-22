---
name: print3d-design
description: Design, measure, slice and print a functional part with Print3D: brackets, enclosures, adapters, spacers, tolerances, STL/STEP, slicers, printers.
---

# Print3D design skill
Never skip measurement: a plausible model is not a measured part.

## 1. Inspect
`capabilities`: `cad` (build123d?), `slicers`, `printers`, `sandbox`. If
`cad.available` is false, call `system_status`, report the fix
(`print3d engines install build123d`) and write no script that cannot run.

## 2. Pick the path
Call `route` first (decomposability, acceptance, host); pass its `record` as
`route=` so `model_build` reports `route_check`. On `fallback: true` nothing
reproduces the reference: report `unblock`, build only if the user accepts, keep
`fallback_taken`.

- Parametric (solid + named features, measured acceptance) -> `model_write`:
  `PARAMS` mm, base z=0, one watertight `build_part()` solid; only this route
  promises size, hole position or fit.
- Organic/not decomposable -> `blender_scene(action="build")`, not a bad
  build123d approximation.
- Resemblance only (photo) -> `generate` + `mesh_fit`; not editable or
  dimensioned, never for a part that must fit.
- Hybrid -> `model_write` body + `blender_scene` element, joined with
  `model_assembly`.
- Too big/assembled -> `model_split` a parametric revision (asset per piece +
  dowels); meshes cannot be split — say so or rebuild.
- Text + picture: text carries acceptance, the picture the look;
  `route(acceptance="both", reference="image")`, expect hybrid; if acceptance is
  unstated ask "look like it, or fit and work like it?". A photo is never a
  dimension source.
- Common shape -> `recipe` (defaults are not requirements); `engine` `cad` ->
  `model_write`, `blender` -> `blender_scene`.
- STEP input -> `input` to `model_build` after `model_show`; handed mesh ->
  `image(action="import")` + `mesh_fit`, keep provenance.
- Multi-view -> `images=[front, left, back, right]` (front first, 2–4) to
  `generate`; `views_check` refuses unrelated pictures — report it, never force
  `verify_views=false`; local routes take the same list.
- Two revisions failing one check, or a dimension-less spec -> re-run `route`
  and change route, not script.

## 3. State "correct" with a spec v2
`model_write` with spec:
{"schema_version":2,"profile":"functional","dimensions":[{"id":"length","measure":"bbox_x","nominal_mm":60,"tolerance_mm":0.2}],"features":[{"id":"bore","type":"hole","diameter_mm":8,"count":1,"position_mm":[0,0],"position_tolerance_mm":0.3,"tolerance_mm":0.15},{"id":"wall","type":"wall","min_mm":2.0,"tolerance_mm":0.2}]}
Only `measured` and `user` sources can block; `assumed`/`listing` are advisory.
Holes need STEP for exact measurement; otherwise Print3D falls back to Z-axis
STL sections and says so.

## 4. Build and look
`model_build` -> checks -> `model_preview` -> `model_measure` + `model_validate`;
compare the preview to the requirement, not the script; one change per revision.
Image-to-model: open `model_preview(quality="render")` and the reference; name
three concrete differences (proportions, placement, symmetry, orientation,
missing parts); three rounds max, then re-run `route` or ask. Quantify with
`model_likeness` (mask derived when none passed); low IoU means change
geometry, not slicer.

## 5. Slice
On an organic route (`concept`, `organic_reference`, `photo_replica_planar`)
report `mean_iou`/`iou` before slicing; `model_report` records it.
`printability_check` with target -> `slice(action="plan")` dry-runs profiles,
warnings and bed fit; `slice(action="run")` only after `ready=true` and user
agreement.

## 6. Print safely
`send` needs exact `PRINT <printer> <slice>`; it locks the printer, dedupes
G-code, rechecks idle and refuses a model mismatch. Printing is the user's
decision — ask first; never claim success without `printer(action="status")` or
a photo.

## Failure rules
One change per revision; append with `asset_id`, never overwrite history. A
missing measurement is `needs_evidence`; never invent a value. If slicer or
printer is unavailable, stop at the last verified step and say what is missing.
No arbitrary shell commands or models from untrusted URLs.
