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

- Common functional shape: `recipe(action="list")`, then
  `recipe(action="render")` with dimensions. Review the returned script and
  spec; do not treat defaults as requirements. A rendered recipe names its
  `engine`: `cad` scripts go to `model_write`, `blender` scripts go to
  `blender_scene(action="build")`.
- New geometry: write build123d yourself. Contract: `PARAMS` in millimetres,
  base on z=0, one watertight solid, `build_part()` returns it.
- Input STEP: pass `input` to `model_build`; edit with build123d only after
  `model_show` documents the original.
- Mesh/image: `image(action="import"|"generate")`, then `mesh_fit` or a
  Blender scene; keep the source mesh as provenance.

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

## 5. Check printability and slice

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
