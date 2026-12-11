---
name: print3d-blender
description: Build, inspect, render and repair parametric 3D models with the Print3D Blender tools. Use when a request involves organic or sculpted shapes, bevelled or boolean geometry, a Cycles studio render, a turntable, an existing .blend file, or when build123d alone cannot express the shape.
---

# Print3D Blender skill

`blender_scene` is one entry point with four actions: `build`, `inspect`,
`rollback`, `attach`. It is the only Blender build entry point in this version;
there is no separate flat tool name.

## Contract for `action="build"`

- `script` is Python that runs inside `blender -b --factory-startup`.
  Allowed imports: `bpy`, `bmesh`, `mathutils`, `math`, `random`, `re`, `json`,
  `itertools`, `functools`, `sys`.
- `ops=[{"op": ...}, ...]` is the reviewed alternative to `script`: it compiles
  to the same bpy code, so the safety check, export, repair, render and
  revisions are identical. `blender_scene(action="ops")` returns the live verb
  table with keys, defaults and one runnable example per verb. Use `ops` when
  it covers the part; keep `script` for vertex-level edits, imported meshes and
  anything the table cannot express.
- Pass exactly one of `script` or `ops`, never both.
- Units are millimetres: one Blender unit is one millimetre.
- Base the part on `z = 0`; keep one closed mesh (or a clearly separated
  assembly) and avoid loose geometry.
- Export happens after the script: every mesh object is written to `model.stl`
  and `model.glb`. Do not call `bpy.ops.wm.stl_export` yourself.
- `confirm` is `BLENDER <name>` for a new asset or `BLENDER <asset_id>` to add
  a revision.

### Example op program

```json
[
  {"op": "cylinder", "radius": 19, "height": 22, "name": "knob"},
  {"op": "bevel", "target": "knob", "width": 1.2, "segments": 4},
  {"op": "cylinder", "radius": 3, "height": 24, "name": "shaft"},
  {"op": "cut", "target": "knob", "tool": "shaft"}
]
```

The result is a normal revision whose stored `model.py` is the generated bpy
script, so `inspect`, `rollback` and `attach` work unchanged.

## What the build returns

- `facts`: objects, vertices, triangles, bounding box, hidden objects.
- `checks`: watertight, boundary/non-manifold edges, volume.
- `evidence`: geometry verdict, printability, and optional `spec` verdict.
- `render`: engine, views, seconds and PNG paths. Default `render="views"`
  (Cycles, 400x300, four orthographic views); `hero` is one larger shot,
  `turntable` adds an orbit GIF, `none` skips rendering.
- `scene.blend` is archived for `action="inspect"` and repair.

## Stage 0 — draft before dimensions

Draft the part before writing numbers:

- Agree on the overall size range, the unit (millimetres), how it splits into
  parts, the interface list and the acceptance gate.
- In this stage do **not** report millimetre precision, count triangles or run
  `printability_check` to draw conclusions. Proportions and part boundaries are
  enough.
- Never invent a number the spec does not contain. If a dimension, clearance or
  overlap is missing, ask for it instead of choosing one.
- A draft is done when the scope, units, interfaces and gate are written down,
  not when the mesh looks right.

## Workflow

1. Sketch the part as an `ops` program, or a script when the table cannot
   express it.
2. `blender_scene(action="build", ...)`, then look at the rendered views.
3. If the part is wrong, edit the script and build a new revision.
4. `blender_scene(action="inspect", asset_id=...)` to read facts and evidence.
5. `blender_scene(action="rollback", asset_id=..., revision="v00N",
   confirm="ROLLBACK <asset_id>")` re-opens a good revision and closes
   later built ones.
6. Slice with `slice(action="plan", ...)` then `slice(action="run", ...)`.

## Optional live GUI

`action="attach"` pings a Blender GUI running the bundled Print3D Bridge addon
(`print3d.blender_addon`) on `127.0.0.1:9876`. The addon writes a one-time
token to `~/.print3d/bridge-token` (override with
`PRINT3D_BLENDER_TOKEN_FILE`) and checks it on every execution; it only accepts
loopback peers. The client also verifies the bridge identity and returns
`available=false, reason="foreign_bridge"` when another bridge owns the port.
With no bridge it returns `available=false`, and build stays headless. A
scriptless `attach` is a read-only probe and needs no confirmation. Passing
`script=` or `ops=` executes in the live session and writes a screenshot, so it
requires `confirm="ATTACH <port>"`; the result reports `writes_performed=true`
once execution happened. Only attach when the user asks to drive a session they
have open; never require a GUI for a normal build.

## Measurement traps

- A bounding-box overlap is not a real interference. `model_assembly` reports
  `interference_volume_mm3` from the triangles; read that, not the overlap.
- Sampled clearance overestimates the gap between two large parallel surfaces.
  Interpenetration is exact; a measured gap is an estimate.
- Only the pairs you list are checked. Unlisted relationships are not "clear",
  they are simply unchecked.
- A taper is not a scale: move the top vertices to the centre line and merge
  them (`remove_doubles`), or the tip is a degraded flat cap.
- In headless builds avoid context-dependent `bpy.ops`; edit `bmesh` or mesh
  data directly and keep `bpy.ops` for cases you have tested.
- A part that is overlapped, floating or interpenetrating is a geometry fact.
  Whether it carries load is a design question the script cannot answer.

## Safety and honesty

- The script is checked before execution; errors abort before Blender starts.
- Render failure never fails the build: read `render.error` and keep going.
- Blender is an escape hatch, not a measurement device. Use `model_measure`
  and `model_validate` for dimensions; Blender facts are mesh evidence only.
- Do not claim a part is printable from a render. Use `printability_check`,
  then a slice.

## Starter templates

Each block builds one closed part in millimetres with its base at `z = 0`.
Copy it into `script`, keep or edit the constants, and apply the same pattern
to the user's dimensions. They are intentionally plain `bpy` so they inspect
and render with the default pipeline.

### Template: open-top enclosure

```python
import bpy

OUTER = (90.0, 60.0, 35.0)  # x, y, z
WALL = 2.4
FLOOR = 2.0

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, OUTER[2] / 2))
shell = bpy.context.object
shell.name = "enclosure"
shell.scale = OUTER
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

bpy.ops.mesh.primitive_cube_add(
    size=1.0,
    location=(0.0, 0.0, FLOOR + (OUTER[2] - FLOOR) / 2),
)
cavity = bpy.context.object
cavity.name = "cavity"
cavity.scale = (
    OUTER[0] - 2 * WALL,
    OUTER[1] - 2 * WALL,
    OUTER[2] - FLOOR + 1.0,
)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

cut = shell.modifiers.new("cavity", "BOOLEAN")
cut.operation = "DIFFERENCE"
cut.object = cavity
bpy.context.view_layer.objects.active = shell
bpy.ops.object.modifier_apply(modifier=cut.name)
bpy.data.objects.remove(cavity, do_unlink=True)
```

### Template: chamfered knob

```python
import bpy

DIAMETER = 38.0
HEIGHT = 22.0
CHAMFER = 1.2
SHAFT = 6.0

bpy.ops.mesh.primitive_cylinder_add(
    vertices=64,
    radius=DIAMETER / 2,
    depth=HEIGHT,
    location=(0.0, 0.0, HEIGHT / 2),
)
knob = bpy.context.object
knob.name = "knob"
bevel = knob.modifiers.new("chamfer", "BEVEL")
bevel.width = CHAMFER
bevel.segments = 3
bpy.context.view_layer.objects.active = knob
bpy.ops.object.modifier_apply(modifier=bevel.name)

bpy.ops.mesh.primitive_cylinder_add(
    vertices=48,
    radius=SHAFT / 2,
    depth=HEIGHT + 2.0,
    location=(0.0, 0.0, HEIGHT / 2 - 1.0),
)
shaft = bpy.context.object
shaft.name = "shaft_slot"
cut = knob.modifiers.new("shaft", "BOOLEAN")
cut.operation = "DIFFERENCE"
cut.object = shaft
bpy.context.view_layer.objects.active = knob
bpy.ops.object.modifier_apply(modifier=cut.name)
bpy.data.objects.remove(shaft, do_unlink=True)
```

### Template: L bracket with bolt holes

```python
import bpy

WIDTH = 60.0
FLANGE = 40.0
THICK = 5.0
HOLE = 6.6
HOLE_INSET = 10.0

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, THICK / 2))
base = bpy.context.object
base.name = "bracket_base"
base.scale = (WIDTH, FLANGE, THICK)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

# Drill the base before joining: booleans on a self-overlapping joined shell
# can remove the whole mesh in Blender's exact solver.
for x in (-WIDTH / 2 + HOLE_INSET, WIDTH / 2 - HOLE_INSET):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=40,
        radius=HOLE / 2,
        depth=THICK + 4.0,
        location=(x, -FLANGE / 2 + HOLE_INSET, THICK / 2),
    )
    drill = bpy.context.object
    cut = base.modifiers.new("hole", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.object = drill
    bpy.context.view_layer.objects.active = base
    bpy.ops.object.modifier_apply(modifier=cut.name)
    bpy.data.objects.remove(drill, do_unlink=True)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -FLANGE / 2 + THICK / 2, FLANGE / 2))
wall = bpy.context.object
wall.name = "bracket_wall"
wall.scale = (WIDTH, THICK, FLANGE)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

union = base.modifiers.new("union", "BOOLEAN")
union.operation = "UNION"
union.object = wall
bpy.context.view_layer.objects.active = base
bpy.ops.object.modifier_apply(modifier=union.name)
bpy.data.objects.remove(wall, do_unlink=True)
```

### Template: snap-on cable clip

```python
import bpy

LENGTH = 26.0
WIDTH = 22.0
HEIGHT = 14.0
CABLE = 7.0
SLOT = 4.0

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, HEIGHT / 2))
clip = bpy.context.object
clip.name = "cable_clip"
clip.scale = (LENGTH, WIDTH, HEIGHT)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

bpy.ops.mesh.primitive_cylinder_add(
    vertices=48,
    radius=CABLE / 2,
    depth=LENGTH + 4.0,
    rotation=(0.0, 1.5707963, 0.0),
    location=(0.0, 0.0, HEIGHT / 2 + CABLE / 4),
)
bore = bpy.context.object
cut = clip.modifiers.new("bore", "BOOLEAN")
cut.operation = "DIFFERENCE"
cut.object = bore
bpy.context.view_layer.objects.active = clip
bpy.ops.object.modifier_apply(modifier=cut.name)
bpy.data.objects.remove(bore, do_unlink=True)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, HEIGHT - SLOT / 2 + 2.0))
slot = bpy.context.object
slot.scale = (SLOT, WIDTH + 2.0, HEIGHT)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
cut = clip.modifiers.new("slot", "BOOLEAN")
cut.operation = "DIFFERENCE"
cut.object = slot
bpy.context.view_layer.objects.active = clip
bpy.ops.object.modifier_apply(modifier=cut.name)
bpy.data.objects.remove(slot, do_unlink=True)
```
