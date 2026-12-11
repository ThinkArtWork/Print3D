---
name: print3d-blender
description: Build, inspect, render and repair models in Blender: organic or sculpted shapes, booleans, Cycles renders, turntables, .blend files, when build123d cannot express the shape.
---

# Print3D Blender skill
`blender_scene` is the only Blender build entry point; actions: `build`,
`inspect`, `rollback`, `attach` (plus `ops`, `cancel`).

## Contract for `action="build"`

- `script`: Python run in `blender -b --factory-startup`. Allowed imports:
  `bpy`, `bmesh`, `mathutils`, `math`, `random`, `re`, `json`, `itertools`,
  `functools`, `sys`.
- `ops=[{"op": ...}]`: reviewed alternative compiled to the same bpy code, so
  checks/export/repair/render/revisions are identical; `action="ops"` returns
  the verb table (keys, defaults, runnable example). Prefer `ops`; keep `script`
  for vertex edits, imported meshes and anything the table cannot express.
- Pass exactly one of `script`/`ops`. Units: mm (1 Blender unit = 1 mm), base
  `z=0`, one closed mesh (or a clearly separated assembly), no loose geometry.
- Export happens after the script: every mesh object -> `model.stl` +
  `model.glb`; never call `bpy.ops.wm.stl_export` yourself.
- `confirm`: `BLENDER <name>` (new asset) or `BLENDER <asset_id>` (revision).

### Example op program

```json
[
  {"op": "cylinder", "radius": 19, "height": 22, "name": "knob"},
  {"op": "bevel", "target": "knob", "width": 1.2, "segments": 4},
  {"op": "cylinder", "radius": 3, "height": 24, "name": "shaft"},
  {"op": "cut", "target": "knob", "tool": "shaft"}
]
```

Stored `model.py` is the generated script, so `inspect`/`rollback`/`attach` work
unchanged. A build returns `facts`, `checks`, `evidence`, render paths (default
`render="views"`: Cycles 400x300, four orthographic views; `hero`, `turntable`
GIF, `none`) and an archived `scene.blend`.

## Stage 0 — draft before dimensions
First agree size range, mm units, part split, interfaces and acceptance gate.
Do not report millimetre precision, count triangles or conclude from
`printability_check`; never invent a number the spec lacks — ask. A draft is
done when scope, units, interfaces and gate are written, not when the mesh looks
right.

## Workflow
1. Sketch an `ops` program, or a script where the table cannot express it.
2. `blender_scene(action="build", ...)`, then look at the rendered views.
3. Wrong: edit and build a new revision; `action="inspect"` reads facts and
   evidence.
4. `action="rollback", revision="v00N", confirm="ROLLBACK <asset_id>"` re-opens
   a good revision and closes later built ones.
5. `slice(action="plan")`, then `slice(action="run")`.

## Optional live GUI
`action="attach"` pings the bundled Print3D Bridge addon on `127.0.0.1:9876`:
loopback only, verifies identity, reports `reason="foreign_bridge"` if another
bridge owns the port. Scriptless attach is a read-only probe; `script=`/`ops=`
runs in the live session, writes a screenshot and needs `confirm="ATTACH <port>"`
(`writes_performed=true`). Attach only to drive a session the user has open;
normal builds never need a GUI.

## Measurement traps
- A bbox overlap is not interference: read `interference_volume_mm3` from
  `model_assembly`. Sampled clearance overestimates gaps between large parallel
  surfaces; interpenetration is exact, a gap is an estimate.
- Only the pairs you list are checked; unlisted ones are unchecked, not clear.
- A taper is not a scale: move top vertices to the centre line and merge them,
  or the tip is a degraded flat cap.
- In headless builds avoid context-dependent `bpy.ops`; edit `bmesh` or mesh
  data directly. Overlap/interpenetration is a geometry fact; whether it carries
  load is a design question the script cannot answer.

## Safety and honesty
- The script is checked before execution and errors abort before Blender
  starts; render failure never fails the build — read `render.error`.
- Blender is an escape hatch, not a measurement device: use `model_measure` and
  `model_validate` for dimensions, and `printability_check` (then a slice)
  before claiming a part is printable. Never claim it from a render.

## Starter templates
Each block builds one closed mm part with base at `z = 0`; copy it into
`script`, edit constants, apply the pattern to the user's dimensions.

### Template: open-top enclosure

```python
import bpy

OUTER, WALL, FLOOR = (90.0, 60.0, 35.0), 2.4, 2.0


def cube(name, scale, at):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=at)
    o = bpy.context.object
    o.name, o.scale = name, scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return o


def cut(target, tool):
    m = target.modifiers.new("cut", "BOOLEAN")
    m.operation, m.object = "DIFFERENCE", tool
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(tool, do_unlink=True)


shell = cube("enclosure", OUTER, (0.0, 0.0, OUTER[2] / 2))
cavity = cube(
    "cavity",
    (OUTER[0] - 2 * WALL, OUTER[1] - 2 * WALL, OUTER[2] - FLOOR + 1.0),
    (0.0, 0.0, FLOOR + (OUTER[2] - FLOOR) / 2),
)
cut(shell, cavity)
```

### Template: chamfered knob

```python
import bpy

DIAMETER, HEIGHT, CHAMFER, SHAFT = 38.0, 22.0, 1.2, 6.0
bpy.ops.mesh.primitive_cylinder_add(
    vertices=64, radius=DIAMETER / 2, depth=HEIGHT, location=(0.0, 0.0, HEIGHT / 2)
)
knob = bpy.context.object
bevel = knob.modifiers.new("bevel", "BEVEL")
bevel.width, bevel.segments = CHAMFER, 3
bpy.context.view_layer.objects.active = knob
bpy.ops.object.modifier_apply(modifier=bevel.name)

bpy.ops.mesh.primitive_cylinder_add(
    vertices=48, radius=SHAFT / 2, depth=HEIGHT + 2.0, location=(0.0, 0.0, HEIGHT / 2 - 1.0)
)
shaft = bpy.context.object
cut = knob.modifiers.new("shaft", "BOOLEAN")
cut.operation, cut.object = "DIFFERENCE", shaft
bpy.context.view_layer.objects.active = knob
bpy.ops.object.modifier_apply(modifier=cut.name)
bpy.data.objects.remove(shaft, do_unlink=True)
```

### Template: L bracket with bolt holes

```python
import bpy

WIDTH, FLANGE, THICK, HOLE, HOLE_INSET = 60.0, 40.0, 5.0, 6.6, 10.0


def cube(name, scale, at):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=at)
    o = bpy.context.object
    o.name, o.scale = name, scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return o


def boolean(target, tool, op="DIFFERENCE"):
    m = target.modifiers.new("bool", "BOOLEAN")
    m.operation, m.object = op, tool
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(tool, do_unlink=True)


base = cube("bracket_base", (WIDTH, FLANGE, THICK), (0.0, 0.0, THICK / 2))

# Drill the base before joining: a boolean on a self-overlapping joined shell
# can remove the whole mesh in Blender's exact solver.
for x in (-WIDTH / 2 + HOLE_INSET, WIDTH / 2 - HOLE_INSET):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=40,
        radius=HOLE / 2,
        depth=THICK + 4.0,
        location=(x, -FLANGE / 2 + HOLE_INSET, THICK / 2),
    )
    boolean(base, bpy.context.object)

wall = cube("bracket_wall", (WIDTH, THICK, FLANGE), (0.0, -FLANGE / 2 + THICK / 2, FLANGE / 2))
boolean(base, wall, "UNION")
```

### Template: snap-on cable clip

```python
import bpy

LENGTH, WIDTH, HEIGHT, CABLE, SLOT = 26.0, 22.0, 14.0, 7.0, 4.0


def cut(target, tool):
    m = target.modifiers.new("cut", "BOOLEAN")
    m.operation, m.object = "DIFFERENCE", tool
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(tool, do_unlink=True)


bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, HEIGHT / 2))
clip = bpy.context.object
clip.name, clip.scale = "cable_clip", (LENGTH, WIDTH, HEIGHT)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

bpy.ops.mesh.primitive_cylinder_add(
    vertices=48,
    radius=CABLE / 2,
    depth=LENGTH + 4.0,
    rotation=(0.0, 1.5707963, 0.0),
    location=(0.0, 0.0, HEIGHT / 2 + CABLE / 4),
)
cut(clip, bpy.context.object)

bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, HEIGHT - SLOT / 2 + 2.0))
slot = bpy.context.object
slot.scale = (SLOT, WIDTH + 2.0, HEIGHT)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
cut(clip, slot)
```
