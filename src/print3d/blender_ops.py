"""A reviewed operation vocabulary for Blender, compiled to a bpy script.

Why a table instead of free-form scripts
----------------------------------------
An agent writing raw ``bpy`` has to remember traps that are invisible in the
API: scale must be applied before a bevel measures it, a boolean on a joined
self-overlapping shell can delete the whole mesh, ``bpy.ops.object.modifier_apply``
silently does nothing unless the object is active.  Each of those is a line
here, written once and reviewed, instead of a line the model rediscovers on
every call.

Three rules shape the surface (borrowed from a Blender-side declarative
project, arturo-blender):

1. what you cannot do without is a required key; sane defaults stay optional;
2. one verb per action — ``cut`` / ``unite`` / ``intersect``, never
   ``boolean(mode=...)``;
3. a verb that acts on a part takes the part and leaves it as the current
   target, so a program reads top to bottom without reloading context.

Scope
-----
This module only *compiles*.  Nothing here imports or touches ``bpy``: the
result is a script that goes through the existing ``blender_scene`` pipeline,
so the sandbox, preflight, export, render and attach paths are unchanged.
Worker-thread execution and mid-run abort are deliberately out of scope — they
need an interpreter, not a compiler, and the op table is the prerequisite for
that decision, not the conclusion.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .errors import InvalidArgument

#: A program longer than this is a sign the model is scripting, not composing.
MAX_OPS = 200

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_. -]{0,63}$")
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


# ---------------------------------------------------------------------------
# table types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Param:
    """One key of one verb.

    ``default`` of ``None`` means "computed at emit time" (a part usually sits
    on the bed, so ``at`` depends on the part's own height).  A param with
    ``required=False`` and a real default is a genuine attribute.
    """

    name: str
    kind: str
    required: bool = True
    default: Any = None
    doc: str = ""


@dataclass(frozen=True)
class Op:
    verb: str
    summary: str
    params: tuple[Param, ...]
    example: tuple[dict[str, Any], ...]
    emit: Callable[[_Emitter, dict[str, Any], int], None]


@dataclass
class _Emitter:
    lines: list[str] = field(default_factory=list)
    current: str = ""
    count: int = 0
    uses_bmesh: bool = False
    names: dict[str, str] = field(default_factory=dict)

    def emit(self, line: str = "") -> None:
        self.lines.append(line)

    def new_var(self) -> str:
        self.count += 1
        return f"o{self.count}"

    def resolve(self, target: str | None, index: int, verb: str) -> str:
        if target is None:
            if not self.current:
                raise InvalidArgument(
                    f"op {index} ({verb}) has nothing to act on",
                    hint="Create a part first, or pass the name of an earlier part as target.",
                )
            return self.current
        if target not in self.names:
            raise InvalidArgument(
                f"op {index} ({verb}) names an unknown target: {target!r}",
                hint=_available(self.names),
                details={"target": target, "known": sorted(self.names)},
            )
        return self.names[target]


# ---------------------------------------------------------------------------
# value helpers
# ---------------------------------------------------------------------------


def _available(names: dict[str, str]) -> str:
    if not names:
        return "No part has been created yet."
    return f"Parts in this program: {', '.join(sorted(names))}."


def _vec(value: Sequence[float]) -> str:
    x, y, z = value
    return f"({float(x)!r}, {float(y)!r}, {float(z)!r})"


def _rgba(value: Sequence[float]) -> str:
    r, g, b, a = value
    return f"({float(r)!r}, {float(g)!r}, {float(b)!r}, {float(a)!r})"


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _validate(op: Op, raw: dict[str, Any], index: int) -> dict[str, Any]:
    """Check one op's keys; return the values with defaults filled in."""

    known = {param.name for param in op.params}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise InvalidArgument(
            f"op {index} ({op.verb}) has unknown key(s): {', '.join(unknown)}",
            hint=f"{op.verb} takes: {', '.join(p.name for p in op.params)}.",
            details={"op": op.verb, "unknown": unknown},
        )

    values: dict[str, Any] = {}
    for param in op.params:
        if param.name not in raw:
            if param.required:
                raise InvalidArgument(
                    f"op {index} ({op.verb}) is missing {param.name!r}",
                    hint=f"{op.verb} takes: {', '.join(p.name for p in op.params)}. "
                    f"{param.name}: {param.doc}",
                    details={"op": op.verb, "parameter": param.name},
                )
            values[param.name] = param.default
            continue
        values[param.name] = _check_value(op, param, raw[param.name], index)
    return values


def _check_value(op: Op, param: Param, value: Any, index: int) -> Any:
    label = f"op {index} ({op.verb}) {param.name}"
    kind = param.kind

    def fail(message: str) -> InvalidArgument:
        return InvalidArgument(
            f"{label} {message}",
            hint=f"{param.name}: {param.doc}",
            details={"op": op.verb, "parameter": param.name},
        )

    if kind in {"mm", "mm_pos", "degrees"}:
        if not _is_number(value):
            raise fail("must be a number")
        if kind == "mm_pos" and float(value) <= 0:
            raise fail("must be greater than zero")
        return float(value)

    if kind == "vec":
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 3:
            raise fail("must be three numbers")
        if not all(_is_number(part) for part in value):
            raise fail("must be three numbers")
        return tuple(float(part) for part in value)

    if kind == "vec_pos":
        coords = _check_value(op, Param(param.name, "vec", doc=param.doc), value, index)
        if any(part <= 0 for part in coords):
            raise fail("must be three numbers greater than zero")
        return coords

    if kind in {"count", "count_min2"}:
        if isinstance(value, bool) or not isinstance(value, int):
            raise fail("must be an integer")
        if value < (2 if kind == "count_min2" else 1):
            raise fail("must be at least 2" if kind == "count_min2" else "must be at least 1")
        return int(value)

    if kind == "name":
        if not isinstance(value, str) or not _NAME_RE.match(value):
            raise fail("must be a short name starting with a letter")
        return value

    if kind == "hex":
        if not isinstance(value, str) or not _HEX_RE.match(value):
            raise fail("must be a colour like '#C0392B'")
        return value.lstrip("#")

    if kind == "axis":
        if value not in {"x", "y", "z"}:
            raise fail("must be 'x', 'y' or 'z'")
        return value

    raise AssertionError(f"unhandled param kind {kind!r}")  # pragma: no cover


# ---------------------------------------------------------------------------
# emit helpers
# ---------------------------------------------------------------------------


def _claim(em: _Emitter, index: int, default_name: str, name: str | None) -> str:
    """Return the object name for a created part, refusing duplicates."""

    chosen = name or default_name
    if chosen in em.names:
        raise InvalidArgument(
            f"op {index} creates a second part named {chosen!r}",
            hint="Give each part a distinct name so a later cut/unite can name it.",
            details={"name": chosen},
        )
    return chosen


def _place(em: _Emitter, var: str, name: str) -> None:
    em.emit(f"{var}.name = {name!r}")
    em.names[name] = var
    em.current = var


def _box(p: dict[str, Any]) -> tuple[float, float, float]:
    return p["x"], p["y"], p["z"]


def _at(values: dict[str, Any], fallback: tuple[float, float, float]) -> tuple[float, float, float]:
    given = values.get("at")
    return fallback if given is None else tuple(given)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------


def _emit_box(em: _Emitter, v: dict[str, Any], index: int) -> None:
    x, y, z = _box(v)
    at = _at(v, (0.0, 0.0, z / 2))
    var = em.new_var()
    em.emit(f"# {index}. box {x:g} x {y:g} x {z:g}")
    em.emit(f"bpy.ops.mesh.primitive_cube_add(size=1.0, location={_vec(at)})")
    em.emit(f"{var} = bpy.context.object")
    name = _claim(em, index, f"box_{index}", v.get("name"))
    em.emit(f"{var}.scale = {_vec((x, y, z))}")
    em.emit(f"bpy.context.view_layer.objects.active = {var}")
    em.emit("bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)")
    _place(em, var, name)


def _emit_cylinder(em: _Emitter, v: dict[str, Any], index: int) -> None:
    radius, height = v["radius"], v["height"]
    at = _at(v, (0.0, 0.0, height / 2))
    var = em.new_var()
    em.emit(f"# {index}. cylinder r{radius:g} h{height:g}")
    em.emit(
        "bpy.ops.mesh.primitive_cylinder_add("
        f"vertices={v['vertices']}, radius={radius!r}, depth={height!r}, location={_vec(at)})"
    )
    em.emit(f"{var} = bpy.context.object")
    _place(em, var, _claim(em, index, f"cylinder_{index}", v.get("name")))


def _emit_sphere(em: _Emitter, v: dict[str, Any], index: int) -> None:
    radius = v["radius"]
    at = _at(v, (0.0, 0.0, radius))
    var = em.new_var()
    em.emit(f"# {index}. sphere r{radius:g}")
    em.emit(
        "bpy.ops.mesh.primitive_uv_sphere_add("
        f"segments={v['segments']}, ring_count={v['rings']}, radius={radius!r}, "
        f"location={_vec(at)})"
    )
    em.emit(f"{var} = bpy.context.object")
    _place(em, var, _claim(em, index, f"sphere_{index}", v.get("name")))


def _emit_cone(em: _Emitter, v: dict[str, Any], index: int) -> None:
    radius, height = v["radius"], v["height"]
    at = _at(v, (0.0, 0.0, height / 2))
    var = em.new_var()
    em.emit(f"# {index}. cone r{radius:g} to r{v['top_radius']:g} h{height:g}")
    em.emit(
        "bpy.ops.mesh.primitive_cone_add("
        f"vertices={v['vertices']}, radius1={radius!r}, radius2={v['top_radius']!r}, "
        f"depth={height!r}, location={_vec(at)})"
    )
    em.emit(f"{var} = bpy.context.object")
    _place(em, var, _claim(em, index, f"cone_{index}", v.get("name")))


def _emit_torus(em: _Emitter, v: dict[str, Any], index: int) -> None:
    major, minor = v["major_radius"], v["minor_radius"]
    at = _at(v, (0.0, 0.0, minor))
    var = em.new_var()
    em.emit(f"# {index}. torus R{major:g} r{minor:g}")
    em.emit(
        "bpy.ops.mesh.primitive_torus_add("
        f"major_radius={major!r}, minor_radius={minor!r}, location={_vec(at)})"
    )
    em.emit(f"{var} = bpy.context.object")
    _place(em, var, _claim(em, index, f"torus_{index}", v.get("name")))


# ---------------------------------------------------------------------------
# transform
# ---------------------------------------------------------------------------


def _emit_move(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "move")
    em.emit(f"# {index}. move {var} by {v['dx']:g} {v['dy']:g} {v['dz']:g}")
    em.emit(
        f"{var}.location = ({var}.location.x + {v['dx']!r}, "
        f"{var}.location.y + {v['dy']!r}, {var}.location.z + {v['dz']!r})"
    )
    em.current = var


def _emit_rotate(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "rotate")
    rx, ry, rz = (math.radians(v[key]) for key in ("rx", "ry", "rz"))
    em.emit(f"# {index}. rotate {var} {v['rx']:g} {v['ry']:g} {v['rz']:g} degrees")
    em.emit(f"{var}.rotation_euler = {_vec((rx, ry, rz))}")
    em.emit(f"bpy.context.view_layer.objects.active = {var}")
    em.emit("bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)")
    em.current = var


def _emit_scale(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "scale")
    em.emit(f"# {index}. scale {var} by {v['fx']:g} {v['fy']:g} {v['fz']:g}")
    em.emit(
        f"{var}.scale = ({var}.scale.x * {v['fx']!r}, "
        f"{var}.scale.y * {v['fy']!r}, {var}.scale.z * {v['fz']!r})"
    )
    em.emit(f"bpy.context.view_layer.objects.active = {var}")
    em.emit("bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)")
    em.current = var


# ---------------------------------------------------------------------------
# modifiers
# ---------------------------------------------------------------------------


def _add_modifier(em: _Emitter, var: str, index: int, kind: str, tag: str) -> str:
    mod = f"m{index}"
    em.emit(f"{mod} = {var}.modifiers.new({tag + '_' + str(index)!r}, {kind!r})")
    return mod


def _apply_modifier(em: _Emitter, var: str, mod: str) -> None:
    em.emit(f"bpy.context.view_layer.objects.active = {var}")
    em.emit(f"bpy.ops.object.modifier_apply(modifier={mod}.name)")


def _emit_bevel(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "bevel")
    em.emit(f"# {index}. bevel {var} {v['width']:g} mm x {v['segments']}")
    mod = _add_modifier(em, var, index, "BEVEL", "bevel")
    em.emit(f"{mod}.width = {v['width']!r}")
    em.emit(f"{mod}.segments = {v['segments']}")
    em.emit(f"{mod}.limit_method = 'ANGLE'")
    _apply_modifier(em, var, mod)
    em.current = var


def _emit_subsurf(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "subsurf")
    em.emit(f"# {index}. subsurf {var} level {v['levels']}")
    mod = _add_modifier(em, var, index, "SUBSURF", "subsurf")
    em.emit(f"{mod}.levels = {v['levels']}")
    em.emit(f"{mod}.render_levels = {v['levels']}")
    _apply_modifier(em, var, mod)
    em.current = var


def _emit_solidify(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "solidify")
    em.emit(f"# {index}. solidify {var} {v['thickness']:g} mm")
    mod = _add_modifier(em, var, index, "SOLIDIFY", "solidify")
    em.emit(f"{mod}.thickness = {v['thickness']!r}")
    em.emit(f"{mod}.offset = 0.0")
    _apply_modifier(em, var, mod)
    em.current = var


def _emit_array(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "array")
    em.emit(f"# {index}. array {var} x {v['count']} step {_vec(v['offset'])}")
    mod = _add_modifier(em, var, index, "ARRAY", "array")
    em.emit(f"{mod}.count = {v['count']}")
    em.emit(f"{mod}.use_relative_offset = False")
    em.emit(f"{mod}.use_constant_offset = True")
    em.emit(f"{mod}.constant_offset_displace = {_vec(v['offset'])}")
    _apply_modifier(em, var, mod)
    em.current = var


def _emit_mirror(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "mirror")
    axis = {"x": 0, "y": 1, "z": 2}[v["axis"]]
    em.emit(f"# {index}. mirror {var} on {v['axis']}")
    mod = _add_modifier(em, var, index, "MIRROR", "mirror")
    em.emit(f"{mod}.use_axis[{axis}] = True")
    _apply_modifier(em, var, mod)
    em.current = var


def _emit_boolean(em: _Emitter, v: dict[str, Any], index: int, operation: str, verb: str) -> None:
    var = em.resolve(v["target"], index, verb)
    tool_name = v["tool"]
    if tool_name not in em.names:
        raise InvalidArgument(
            f"op {index} ({verb}) names an unknown tool: {tool_name!r}",
            hint=_available(em.names),
            details={"tool": tool_name, "known": sorted(em.names)},
        )
    if em.names[tool_name] == var:
        raise InvalidArgument(
            f"op {index} ({verb}) uses {tool_name!r} on itself",
            hint="The tool must be a different part from the target.",
        )
    tool = em.names[tool_name]
    em.emit(f"# {index}. {verb} {var} with {tool_name}")
    mod = _add_modifier(em, var, index, "BOOLEAN", verb)
    em.emit(f"{mod}.operation = {operation!r}")
    em.emit(f"{mod}.solver = 'EXACT'")
    em.emit(f"{mod}.object = {tool}")
    _apply_modifier(em, var, mod)
    em.emit(f"bpy.data.objects.remove({tool}, do_unlink=True)")
    em.names.pop(tool_name, None)
    em.current = var


def _emit_cut(em: _Emitter, v: dict[str, Any], index: int) -> None:
    _emit_boolean(em, v, index, "DIFFERENCE", "cut")


def _emit_unite(em: _Emitter, v: dict[str, Any], index: int) -> None:
    _emit_boolean(em, v, index, "UNION", "unite")


def _emit_intersect(em: _Emitter, v: dict[str, Any], index: int) -> None:
    _emit_boolean(em, v, index, "INTERSECT", "intersect")


def _emit_bevel_upright(em: _Emitter, v: dict[str, Any], index: int) -> None:
    """Round only the upright edges — the tray trick, behind one verb."""

    var = em.resolve(v.get("target"), index, "bevel_upright")
    em.uses_bmesh = True
    em.emit(f"# {index}. bevel_upright {var} {v['width']:g} mm x {v['segments']}")
    em.emit("bm = bmesh.new()")
    em.emit(f"bm.from_mesh({var}.data)")
    em.emit("picked = []")
    em.emit("for edge in bm.edges:")
    em.emit("    a = edge.verts[0].co")
    em.emit("    b = edge.verts[1].co")
    em.emit("    if abs(a.z - b.z) > 1e-6 and abs(a.x - b.x) < 1e-6 and abs(a.y - b.y) < 1e-6:")
    em.emit("        picked.append(edge)")
    em.emit("if picked:")
    em.emit(
        "    bmesh.ops.bevel(bm, geom=picked, offset="
        f"{v['width']!r}, offset_type='OFFSET', segments={v['segments']}, "
        "profile=0.5, affect='EDGES', clamp_overlap=True)"
    )
    em.emit(f"bm.to_mesh({var}.data)")
    em.emit("bm.free()")
    em.emit(f"{var}.data.update()")
    em.current = var


# ---------------------------------------------------------------------------
# appearance and scene
# ---------------------------------------------------------------------------


def _emit_paint(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "paint")
    hexcode = v["color"]
    rgb = tuple(round(int(hexcode[i : i + 2], 16) / 255, 4) for i in (0, 2, 4))
    em.emit(f"# {index}. paint {var} #{hexcode}")
    em.emit(f"mat = bpy.data.materials.new('paint_{index}')")
    em.emit(f"mat.diffuse_color = {_rgba(rgb + (1.0,))}")
    em.emit("mat.use_nodes = True")
    em.emit("bsdf = mat.node_tree.nodes.get('Principled BSDF')")
    em.emit("if bsdf is not None:")
    em.emit(f"    bsdf.inputs['Base Color'].default_value = {_rgba(rgb + (1.0,))}")
    em.emit(f"{var}.data.materials.append(mat)")
    em.current = var


def _emit_smooth(em: _Emitter, v: dict[str, Any], index: int) -> None:
    var = em.resolve(v.get("target"), index, "smooth")
    em.emit(f"# {index}. smooth {var}")
    em.emit(f"for poly in {var}.data.polygons:")
    em.emit("    poly.use_smooth = True")
    em.current = var


def _emit_clear(em: _Emitter, v: dict[str, Any], index: int) -> None:
    em.emit(f"# {index}. clear_scene")
    em.emit("for ob in list(bpy.data.objects):")
    em.emit("    bpy.data.objects.remove(ob, do_unlink=True)")
    em.names.clear()
    em.current = ""


def _emit_select(em: _Emitter, v: dict[str, Any], index: int) -> None:
    name = v["name"]
    if name not in em.names:
        raise InvalidArgument(
            f"op {index} (select) names an unknown part: {name!r}",
            hint=_available(em.names),
            details={"name": name, "known": sorted(em.names)},
        )
    var = em.new_var()
    em.emit(f"# {index}. select {name}")
    em.emit(f"{var} = bpy.data.objects[{name!r}]")
    em.current = var


# ---------------------------------------------------------------------------
# the table
# ---------------------------------------------------------------------------

_AT = Param("at", "vec", required=False, doc="centre in mm; defaults to sitting on the bed")
_NAME = Param("name", "name", required=False, doc="name other verbs use to point at this part")
_VERTICES = Param("vertices", "count_min2", required=False, default=64, doc="radial segments")
_TARGET = Param(
    "target", "name", required=False, doc="part name; defaults to the last part touched"
)
#: Booleans must name the part that survives: the tool is normally the most
#: recently created object, so "whatever is current" would silently pick the
#: cutter and ask to subtract a part from itself.
_TARGET_REQUIRED = Param("target", "name", doc="name of the part that survives")

OPS: dict[str, Op] = {
    "box": Op(
        verb="box",
        summary="Rectangular block, base on the bed by default.",
        params=(
            Param("x", "mm_pos", doc="size along X in mm"),
            Param("y", "mm_pos", doc="size along Y in mm"),
            Param("z", "mm_pos", doc="size along Z in mm"),
            _AT,
            _NAME,
        ),
        example=({"op": "box", "x": 40, "y": 30, "z": 10},),
        emit=_emit_box,
    ),
    "cylinder": Op(
        verb="cylinder",
        summary="Cylinder standing on Z, centred on XY.",
        params=(
            Param("radius", "mm_pos", doc="radius in mm"),
            Param("height", "mm_pos", doc="height in mm"),
            _AT,
            _NAME,
            _VERTICES,
        ),
        example=({"op": "cylinder", "radius": 12, "height": 20},),
        emit=_emit_cylinder,
    ),
    "sphere": Op(
        verb="sphere",
        summary="UV sphere.",
        params=(
            Param("radius", "mm_pos", doc="radius in mm"),
            _AT,
            _NAME,
            Param("segments", "count_min2", required=False, default=32, doc="longitude count"),
            Param("rings", "count_min2", required=False, default=16, doc="latitude count"),
        ),
        example=({"op": "sphere", "radius": 15},),
        emit=_emit_sphere,
    ),
    "cone": Op(
        verb="cone",
        summary="Cone or truncated cone standing on Z.",
        params=(
            Param("radius", "mm_pos", doc="bottom radius in mm"),
            Param("height", "mm_pos", doc="height in mm"),
            Param(
                "top_radius",
                "mm",
                required=False,
                default=0.0,
                doc="top radius; 0 gives a true cone",
            ),
            _AT,
            _NAME,
            _VERTICES,
        ),
        example=({"op": "cone", "radius": 10, "height": 15},),
        emit=_emit_cone,
    ),
    "torus": Op(
        verb="torus",
        summary="Ring lying in XY, sitting on the bed by default.",
        params=(
            Param("major_radius", "mm_pos", doc="centre-line radius in mm"),
            Param("minor_radius", "mm_pos", doc="tube radius in mm"),
            _AT,
            _NAME,
        ),
        example=({"op": "torus", "major_radius": 20, "minor_radius": 4},),
        emit=_emit_torus,
    ),
    "move": Op(
        verb="move",
        summary="Translate a part by a delta in mm; omit the axes that stay put.",
        params=(
            Param("dx", "mm", required=False, default=0.0, doc="X delta in mm"),
            Param("dy", "mm", required=False, default=0.0, doc="Y delta in mm"),
            Param("dz", "mm", required=False, default=0.0, doc="Z delta in mm"),
            _TARGET,
        ),
        example=({"op": "box", "x": 20, "y": 20, "z": 5}, {"op": "move", "dz": 5}),
        emit=_emit_move,
    ),
    "rotate": Op(
        verb="rotate",
        summary="Rotate a part about its own centre, in degrees.",
        params=(
            Param("rx", "degrees", required=False, default=0.0, doc="X degrees"),
            Param("ry", "degrees", required=False, default=0.0, doc="Y degrees"),
            Param("rz", "degrees", required=False, default=0.0, doc="Z degrees"),
            _TARGET,
        ),
        example=({"op": "box", "x": 20, "y": 10, "z": 4}, {"op": "rotate", "rz": 45}),
        emit=_emit_rotate,
    ),
    "scale": Op(
        verb="scale",
        summary="Multiply a part's size about its own centre.",
        params=(
            Param("fx", "mm_pos", doc="X factor"),
            Param("fy", "mm_pos", doc="Y factor"),
            Param("fz", "mm_pos", doc="Z factor"),
            _TARGET,
        ),
        example=(
            {"op": "box", "x": 20, "y": 20, "z": 5},
            {"op": "scale", "fx": 2, "fy": 2, "fz": 1},
        ),
        emit=_emit_scale,
    ),
    "bevel": Op(
        verb="bevel",
        summary="Chamfer or round the sharp edges; applied immediately.",
        params=(
            Param("width", "mm_pos", doc="bevel width in mm"),
            Param("segments", "count_min2", required=False, default=3, doc="roundness"),
            _TARGET,
        ),
        example=(
            {"op": "box", "x": 30, "y": 30, "z": 10},
            {"op": "bevel", "width": 1.2},
        ),
        emit=_emit_bevel,
    ),
    "subsurf": Op(
        verb="subsurf",
        summary="Subdivision surface; applied immediately.",
        params=(
            Param("levels", "count_min2", required=False, default=2, doc="subdivision levels"),
            _TARGET,
        ),
        example=({"op": "sphere", "radius": 10}, {"op": "subsurf", "levels": 2}),
        emit=_emit_subsurf,
    ),
    "solidify": Op(
        verb="solidify",
        summary="Give an open surface a wall thickness.",
        params=(
            Param("thickness", "mm_pos", doc="wall thickness in mm"),
            _TARGET,
        ),
        example=(
            {"op": "cylinder", "radius": 12, "height": 20},
            {"op": "solidify", "thickness": 1.6},
        ),
        emit=_emit_solidify,
    ),
    "array": Op(
        verb="array",
        summary="Repeat a part along a fixed step.",
        params=(
            Param("count", "count_min2", doc="how many copies in total"),
            Param("offset", "vec", doc="step between copies in mm"),
            _TARGET,
        ),
        example=(
            {"op": "box", "x": 10, "y": 10, "z": 4},
            {"op": "array", "count": 3, "offset": [15, 0, 0]},
        ),
        emit=_emit_array,
    ),
    "mirror": Op(
        verb="mirror",
        summary="Mirror a part about its own origin on one axis.",
        params=(
            Param("axis", "axis", required=False, default="x", doc="x, y or z"),
            _TARGET,
        ),
        example=({"op": "box", "x": 10, "y": 20, "z": 4}, {"op": "mirror", "axis": "x"}),
        emit=_emit_mirror,
    ),
    "cut": Op(
        verb="cut",
        summary="Subtract another part; the tool is consumed.",
        params=(
            Param("tool", "name", doc="name of the part to subtract"),
            _TARGET_REQUIRED,
        ),
        example=(
            {"op": "box", "x": 40, "y": 30, "z": 10, "name": "plate"},
            {"op": "cylinder", "radius": 4, "height": 20, "name": "hole"},
            {"op": "cut", "target": "plate", "tool": "hole"},
        ),
        emit=_emit_cut,
    ),
    "unite": Op(
        verb="unite",
        summary="Merge another part into this one; the tool is consumed.",
        params=(
            Param("tool", "name", doc="name of the part to merge"),
            _TARGET_REQUIRED,
        ),
        example=(
            {"op": "box", "x": 40, "y": 30, "z": 5, "name": "base"},
            {"op": "box", "x": 40, "y": 5, "z": 20, "name": "wall"},
            {"op": "unite", "target": "base", "tool": "wall"},
        ),
        emit=_emit_unite,
    ),
    "intersect": Op(
        verb="intersect",
        summary="Keep only the overlap with another part; the tool is consumed.",
        params=(
            Param("tool", "name", doc="name of the part to intersect with"),
            _TARGET_REQUIRED,
        ),
        example=(
            {"op": "box", "x": 40, "y": 40, "z": 10, "name": "block"},
            {"op": "cylinder", "radius": 10, "height": 30, "name": "cutter"},
            {"op": "intersect", "target": "block", "tool": "cutter"},
        ),
        emit=_emit_intersect,
    ),
    "bevel_upright": Op(
        verb="bevel_upright",
        summary="Round only the upright edges, leaving base and rim flat.",
        params=(
            Param("width", "mm_pos", doc="bevel width in mm"),
            Param("segments", "count_min2", required=False, default=4, doc="roundness"),
            _TARGET,
        ),
        example=(
            {"op": "box", "x": 60, "y": 40, "z": 18},
            {"op": "bevel_upright", "width": 6},
        ),
        emit=_emit_bevel_upright,
    ),
    "paint": Op(
        verb="paint",
        summary="Give a part a named material in one step.",
        params=(
            Param("color", "hex", doc="hex colour such as '#C0392B'"),
            _TARGET,
        ),
        example=({"op": "box", "x": 20, "y": 20, "z": 6}, {"op": "paint", "color": "#C0392B"}),
        emit=_emit_paint,
    ),
    "smooth": Op(
        verb="smooth",
        summary="Shade every face smooth.",
        params=(_TARGET,),
        example=({"op": "cylinder", "radius": 10, "height": 8}, {"op": "smooth"}),
        emit=_emit_smooth,
    ),
    "clear_scene": Op(
        verb="clear_scene",
        summary="Remove every object before building.",
        params=(),
        example=(
            {"op": "clear_scene"},
            {"op": "box", "x": 30, "y": 30, "z": 10},
        ),
        emit=_emit_clear,
    ),
    "select": Op(
        verb="select",
        summary="Make an existing part the current target again.",
        params=(Param("name", "name", doc="part name"),),
        example=(
            {"op": "box", "x": 10, "y": 10, "z": 4, "name": "a"},
            {"op": "select", "name": "a"},
        ),
        emit=_emit_select,
    ),
}


# ---------------------------------------------------------------------------
# compile
# ---------------------------------------------------------------------------


def _normalise(raw: Any, index: int) -> tuple[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise InvalidArgument(
            f'op {index} must be an object like {{"op": "box", "x": 10, ...}}',
            details={"op_index": index},
        )
    verb = raw.get("op")
    if not isinstance(verb, str) or not verb:
        raise InvalidArgument(
            f"op {index} is missing the 'op' verb",
            hint=f"Verbs: {', '.join(sorted(OPS))}.",
            details={"op_index": index},
        )
    return verb, {key: value for key, value in raw.items() if key != "op"}


def compile_program(ops: Sequence[Any]) -> str:
    """Turn a list of op objects into a bpy script.

    Validation is fail-fast: the first problem stops the compile and names the
    op index, the key and the valid range, so a client model can fix one thing
    at a time instead of guessing at the whole program.
    """

    if isinstance(ops, (str, bytes)) or not isinstance(ops, Sequence):
        raise InvalidArgument("ops must be a list of {op, ...} objects")
    if not ops:
        raise InvalidArgument("ops is empty", hint="At least one creation verb is required.")
    if len(ops) > MAX_OPS:
        raise InvalidArgument(
            f"program has {len(ops)} ops; the limit is {MAX_OPS}",
            hint="Compose a shorter program; long programs belong in a script.",
        )

    em = _Emitter()
    for index, raw in enumerate(ops, start=1):
        verb, args = _normalise(raw, index)
        op = OPS.get(verb)
        if op is None:
            raise InvalidArgument(
                f"op {index} has an unknown verb: {verb!r}",
                hint=f"Verbs: {', '.join(sorted(OPS))}.",
                details={"op_index": index, "verb": verb},
            )
        em.emit(f'print("PRINT3D_OP {index}/{len(ops)} {verb}", flush=True)')
        op.emit(em, _validate(op, args, index), index)

    if not em.current:
        raise InvalidArgument(
            "program leaves no part in the scene",
            hint="Add a creation verb such as box or cylinder.",
        )

    header = [
        f"# Generated by Print3D from {len(ops)} operation(s). Read it before running it.",
        "# One Blender unit is one millimetre; parts sit on z = 0 unless 'at' says otherwise.",
        "import bpy",
    ]
    if em.uses_bmesh:
        header.append("import bmesh")
    return "\n".join([*header, "", *em.lines, ""])


# ---------------------------------------------------------------------------
# introspection — one table, so the doc cannot go stale
# ---------------------------------------------------------------------------


def catalog() -> list[dict[str, Any]]:
    """Every verb with its parameters and one runnable example, for a client model."""

    return [
        {
            "verb": op.verb,
            "summary": op.summary,
            "params": [
                {
                    "name": param.name,
                    "kind": param.kind,
                    "required": param.required,
                    "default": param.default,
                    "doc": param.doc,
                }
                for param in op.params
            ],
            "example": [dict(item) for item in op.example],
        }
        for op in OPS.values()
    ]


def usage(verb: str) -> str:
    """Usage text for one verb, generated from the same table that runs it."""

    op = OPS.get(verb)
    if op is None:
        raise InvalidArgument(
            f"unknown verb {verb!r}",
            hint=f"Verbs: {', '.join(sorted(OPS))}.",
        )
    lines = [f"{verb} — {op.summary}", "", "parameters:"]
    for param in op.params:
        flag = "required" if param.required else f"optional, default {param.default!r}"
        lines.append(f"  {param.name} ({param.kind}, {flag}) {param.doc}")
    lines += ["", "example:"]
    lines += [f"  {dict(item)!r}" for item in op.example]
    return "\n".join(lines)


__all__ = ["MAX_OPS", "OPS", "Op", "Param", "catalog", "compile_program", "usage"]
