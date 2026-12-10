"""Built-in parametric recipes.

A recipe is a small, reviewed script plus a suggested spec.  It is not a
generator that writes assets: ``recipe_render`` returns the script and the host
decides whether to store it.  That keeps the recipe surface deterministic and
auditable.

Two engines share the surface:

``cad``
    A ``build123d`` script with a ``build_part()`` function.  The host stores it
    with ``model_write`` and runs ``model_build``.
``blender``
    A ``bpy`` script, same ``build_part()`` contract, that the host hands to
    ``blender_scene(action="build")``.  Worth a recipe when the shape needs a
    bevel, a boolean on a dense mesh, or a rounded profile that is awkward to
    express as a 2D sketch.

Both engines produce the same ``PARAMS`` + ``build_part()`` shape so a model
that has learned one recipe can read the other without relearning.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .blender_policy import check_blender_script
from .errors import InvalidArgument
from .script_policy import check_script, summarise

#: Engines a recipe can target; the value is the engine name in the payload.
ENGINES: tuple[str, ...] = ("cad", "blender")


@dataclass(frozen=True)
class Recipe:
    name: str
    title: str
    description: str
    params: dict[str, float]
    build: Callable[[dict[str, float]], tuple[str, dict[str, Any]]]
    engine: str = "cad"


def _params_block(params: dict[str, float]) -> str:
    return ",\n".join(f'    "{key}": {value!r}' for key, value in params.items())


def _indent(body: str) -> str:
    return "\n".join(
        f"    {line}" if line else "" for line in textwrap.dedent(body).strip().splitlines()
    )


def _script(params: dict[str, float], body: str) -> str:
    return (
        "from build123d import *\n\n"
        f"PARAMS = {{\n{_params_block(params)},\n}}\n\n\n"
        "def build_part():\n" + _indent(body) + "\n"
    )


def _blender_script(params: dict[str, float], body: str, *, bmesh: bool = False) -> str:
    """A bpy script with the same PARAMS/build_part() contract as a CAD recipe.

    ``build_part()`` is called at module level: Blender runs the file as a
    script, there is no runner to invoke the function afterwards.
    """

    imports = "import bpy\n" + ("import bmesh\n" if bmesh else "")
    return (
        imports
        + "\n"
        + f"PARAMS = {{\n{_params_block(params)},\n}}\n\n"
        + "# Units are millimetres: one Blender unit is one millimetre, base at z = 0.\n"
        + "def build_part():\n"
        + _indent(body)
        + "\n\n\nbuild_part()\n"
    )


def _bracket(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    part = Box(PARAMS["length"], PARAMS["width"], PARAMS["thickness"],
               align=(Align.CENTER, Align.CENTER, Align.MIN))
    x = PARAMS["length"] / 2 - PARAMS["hole_inset"]
    y = PARAMS["width"] / 2 - PARAMS["hole_inset"]
    for cx in (-x, x):
        for cy in (-y, y):
            part -= Location((cx, cy, -1.0)) * Cylinder(
                PARAMS["hole_d"] / 2, PARAMS["thickness"] + 2,
                align=(Align.CENTER, Align.CENTER, Align.MIN))
    return part
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {
                "id": "thickness",
                "measure": "bbox_z",
                "nominal_mm": p["thickness"],
                "tolerance_mm": 0.2,
            },
        ],
        "features": [
            {
                "id": f"hole_{index}",
                "type": "hole",
                "diameter_mm": p["hole_d"],
                "count": 1,
                "position_mm": [cx, cy],
                "position_tolerance_mm": 0.4,
                "tolerance_mm": 0.15,
            }
            for index, (cx, cy) in enumerate(
                [
                    (-(p["length"] / 2 - p["hole_inset"]), -(p["width"] / 2 - p["hole_inset"])),
                    ((p["length"] / 2 - p["hole_inset"]), -(p["width"] / 2 - p["hole_inset"])),
                    (-(p["length"] / 2 - p["hole_inset"]), (p["width"] / 2 - p["hole_inset"])),
                    ((p["length"] / 2 - p["hole_inset"]), (p["width"] / 2 - p["hole_inset"])),
                ],
                start=1,
            )
        ],
    }
    return _script(p, body), spec


def _spacer(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    part = Cylinder(PARAMS["outer_d"] / 2, PARAMS["height"],
                    align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Location((0, 0, -1.0)) * Cylinder(
        PARAMS["inner_d"] / 2, PARAMS["height"] + 2,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return part
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "outer_d", "measure": "bbox_x", "nominal_mm": p["outer_d"], "tolerance_mm": 0.2},
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "bore",
                "type": "hole",
                "diameter_mm": p["inner_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.2,
                "tolerance_mm": 0.2,
            }
        ],
    }
    return _script(p, body), spec


def _enclosure(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    outer = Box(PARAMS["length"], PARAMS["width"], PARAMS["height"],
                align=(Align.CENTER, Align.CENTER, Align.MIN))
    cavity = Location((0, 0, PARAMS["floor"])) * Box(
        PARAMS["length"] - 2 * PARAMS["wall"],
        PARAMS["width"] - 2 * PARAMS["wall"],
        PARAMS["height"] - PARAMS["floor"] + 1,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return outer - cavity
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "wall",
                "type": "wall",
                "min_mm": p["wall"],
                "tolerance_mm": 0.2,
            }
        ],
    }
    return _script(p, body), spec


def _adapter(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    part = Cylinder(PARAMS["outer_d"] / 2, PARAMS["length"],
                    align=(Align.CENTER, Align.CENTER, Align.MIN))
    part += Cylinder(PARAMS["flange_d"] / 2, PARAMS["flange_t"],
                     align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Location((0, 0, -1.0)) * Cylinder(
        PARAMS["bore_d"] / 2, PARAMS["length"] + 2,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Location((0, 0, PARAMS["length"] - PARAMS["counterbore_depth"])) * Cylinder(
        PARAMS["counterbore_d"] / 2, PARAMS["counterbore_depth"] + 1,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return part
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {
                "id": "flange_d",
                "measure": "bbox_x",
                "nominal_mm": p["flange_d"],
                "tolerance_mm": 0.2,
            },
            {"id": "length", "measure": "bbox_z", "nominal_mm": p["length"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "bore",
                "type": "hole",
                "diameter_mm": p["bore_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.2,
                "tolerance_mm": 0.15,
            },
            {
                "id": "counterbore",
                "type": "hole",
                "diameter_mm": p["counterbore_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.3,
                "tolerance_mm": 0.2,
            },
        ],
    }
    return _script(p, body), spec


def _calibration(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    base = Box(PARAMS["length"], PARAMS["width"], PARAMS["base"],
               align=(Align.CENTER, Align.CENTER, Align.MIN))
    tower = Location((0, 0, PARAMS["base"])) * Box(
        PARAMS["tower_length"], PARAMS["tower_width"], PARAMS["tower"],
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return base + tower
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {
                "id": "height",
                "measure": "bbox_z",
                "nominal_mm": p["base"] + p["tower"],
                "tolerance_mm": 0.2,
            },
        ],
    }
    return _script(p, body), spec


def _knob(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    diameter = PARAMS["diameter"]
    height = PARAMS["height"]
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=96,
        radius=diameter / 2,
        depth=height,
        location=(0.0, 0.0, height / 2),
    )
    knob = bpy.context.object
    knob.name = "knob"

    bevel = knob.modifiers.new("chamfer", "BEVEL")
    bevel.width = PARAMS["chamfer"]
    bevel.segments = 4
    bevel.limit_method = "ANGLE"
    bpy.context.view_layer.objects.active = knob
    bpy.ops.object.modifier_apply(modifier=bevel.name)

    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64,
        radius=PARAMS["shaft_d"] / 2,
        depth=height + 2.0,
        location=(0.0, 0.0, height / 2),
    )
    shaft = bpy.context.object
    shaft.name = "shaft_slot"
    cut = knob.modifiers.new("shaft", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.solver = "EXACT"
    cut.object = shaft
    bpy.context.view_layer.objects.active = knob
    bpy.ops.object.modifier_apply(modifier=cut.name)
    bpy.data.objects.remove(shaft, do_unlink=True)
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {
                "id": "diameter",
                "measure": "bbox_x",
                "nominal_mm": p["diameter"],
                "tolerance_mm": 0.2,
            },
            {
                "id": "diameter_y",
                "measure": "bbox_y",
                "nominal_mm": p["diameter"],
                "tolerance_mm": 0.2,
            },
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "shaft_bore",
                "type": "hole",
                "diameter_mm": p["shaft_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.2,
                "tolerance_mm": 0.15,
            }
        ],
    }
    return _blender_script(p, body), spec


def _cable_clip(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    length = PARAMS["length"]
    width = PARAMS["width"]
    height = PARAMS["height"]
    cable_d = PARAMS["cable_d"]

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, height / 2))
    clip = bpy.context.object
    clip.name = "cable_clip"
    clip.scale = (length, width, height)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    # The bore runs along X so the cable drops in from the top slot.
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64,
        radius=cable_d / 2,
        depth=length + 4.0,
        rotation=(0.0, 1.5707963, 0.0),
        location=(0.0, 0.0, height / 2 + cable_d / 4),
    )
    bore = bpy.context.object
    bore.name = "cable_bore"
    cut = clip.modifiers.new("bore", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.solver = "EXACT"
    cut.object = bore
    bpy.context.view_layer.objects.active = clip
    bpy.ops.object.modifier_apply(modifier=cut.name)
    bpy.data.objects.remove(bore, do_unlink=True)

    bpy.ops.mesh.primitive_cube_add(
        size=1.0, location=(0.0, 0.0, height - PARAMS["slot"] / 2 + 2.0)
    )
    slot = bpy.context.object
    slot.name = "entry_slot"
    slot.scale = (PARAMS["slot"], width + 2.0, height)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    cut = clip.modifiers.new("slot", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.solver = "EXACT"
    cut.object = slot
    bpy.context.view_layer.objects.active = clip
    bpy.ops.object.modifier_apply(modifier=cut.name)
    bpy.data.objects.remove(slot, do_unlink=True)
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "cable_bore",
                "type": "hole",
                "diameter_mm": p["cable_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.2,
                "tolerance_mm": 0.2,
            },
            {
                "id": "side_wall",
                "type": "wall",
                "min_mm": (p["width"] - p["cable_d"]) / 2,
                "tolerance_mm": 0.2,
            },
        ],
    }
    return _blender_script(p, body), spec


def _rounded_tray(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    length = PARAMS["length"]
    width = PARAMS["width"]
    height = PARAMS["height"]
    wall = PARAMS["wall"]
    floor = PARAMS["floor"]

    def round_vertical_edges(obj, radius, segments):
        # Only the four upright edges are rounded, so the part still sits flat
        # on z = 0 and the top rim stays a clean straight lip for the slicer.
        if radius <= 0:
            return
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        picked = []
        for edge in bm.edges:
            a = edge.verts[0].co
            b = edge.verts[1].co
            upright = abs(a.z - b.z) > 1e-6 and abs(a.x - b.x) < 1e-6 and abs(a.y - b.y) < 1e-6
            if upright:
                picked.append(edge)
        if picked:
            bmesh.ops.bevel(
                bm,
                geom=picked,
                offset=radius,
                offset_type="OFFSET",
                segments=segments,
                profile=0.5,
                affect="EDGES",
                clamp_overlap=True,
            )
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, height / 2))
    shell = bpy.context.object
    shell.name = "tray"
    shell.scale = (length, width, height)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    bpy.ops.mesh.primitive_cube_add(
        size=1.0, location=(0.0, 0.0, floor + (height - floor + 1.0) / 2)
    )
    cavity = bpy.context.object
    cavity.name = "cavity"
    cavity.scale = (length - 2 * wall, width - 2 * wall, height - floor + 1.0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    radius = PARAMS["radius"]
    round_vertical_edges(shell, radius, 4)
    round_vertical_edges(cavity, max(radius - wall, 0.4), 4)

    cut = shell.modifiers.new("cavity", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.solver = "EXACT"
    cut.object = cavity
    bpy.context.view_layer.objects.active = shell
    bpy.ops.object.modifier_apply(modifier=cut.name)
    bpy.data.objects.remove(cavity, do_unlink=True)
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "side_wall",
                "type": "wall",
                "min_mm": p["wall"],
                "tolerance_mm": 0.2,
            }
        ],
    }
    return _blender_script(p, body, bmesh=True), spec


RECIPES: dict[str, Recipe] = {
    "bracket": Recipe(
        name="bracket",
        title="Four-hole mounting bracket",
        description="Flat rectangular bracket with four through holes inset from the corners.",
        params={
            "length": 60.0,
            "width": 40.0,
            "thickness": 5.0,
            "hole_d": 3.4,
            "hole_inset": 10.0,
        },
        build=_bracket,
    ),
    "spacer": Recipe(
        name="spacer",
        title="Round spacer / bushing",
        description="Plain cylindrical spacer with a concentric through bore.",
        params={"outer_d": 30.0, "inner_d": 10.0, "height": 12.0},
        build=_spacer,
    ),
    "enclosure": Recipe(
        name="enclosure",
        title="Open-top enclosure",
        description="Rectangular box with a floor and constant wall, open at the top.",
        params={"length": 60.0, "width": 40.0, "height": 25.0, "wall": 2.5, "floor": 3.0},
        build=_enclosure,
    ),
    "adapter_bushing": Recipe(
        name="adapter_bushing",
        title="Flanged adapter bushing",
        description="Flanged bushing with a through bore and a counterbore at the top.",
        params={
            "outer_d": 25.0,
            "flange_d": 35.0,
            "flange_t": 4.0,
            "length": 20.0,
            "bore_d": 10.0,
            "counterbore_d": 16.0,
            "counterbore_depth": 5.0,
        },
        build=_adapter,
    ),
    "calibration": Recipe(
        name="calibration",
        title="Two-step calibration block",
        description="Base plate with a centred tower; measures XY scale and Z steps.",
        params={
            "length": 40.0,
            "width": 30.0,
            "base": 6.0,
            "tower_length": 20.0,
            "tower_width": 15.0,
            "tower": 14.0,
        },
        build=_calibration,
    ),
    "knob": Recipe(
        name="knob",
        title="Chamfered control knob",
        description=(
            "Cylindrical knob with a chamfered top and bottom rim and a concentric "
            "shaft bore. The chamfer is a bevel modifier, so it stays one mesh."
        ),
        params={"diameter": 38.0, "height": 22.0, "chamfer": 1.2, "shaft_d": 8.0},
        build=_knob,
        engine="blender",
    ),
    "cable_clip": Recipe(
        name="cable_clip",
        title="Snap-on cable clip",
        description=(
            "Block with a through bore along X and a top entry slot, so a cable "
            "presses in from above and stays put."
        ),
        params={"length": 26.0, "width": 22.0, "height": 14.0, "cable_d": 7.0, "slot": 4.0},
        build=_cable_clip,
        engine="blender",
    ),
    "rounded_tray": Recipe(
        name="rounded_tray",
        title="Open tray with rounded corners",
        description=(
            "Open-top tray whose four upright edges are filleted; the floor and the "
            "top rim stay flat, so it prints without a chamfered base."
        ),
        params={
            "length": 80.0,
            "width": 60.0,
            "height": 18.0,
            "wall": 2.4,
            "floor": 2.4,
            "radius": 6.0,
        },
        build=_rounded_tray,
        engine="blender",
    ),
}


def _validate(name: str, overrides: dict[str, Any] | None) -> dict[str, float]:
    try:
        recipe = RECIPES[name]
    except KeyError:
        raise InvalidArgument(
            f"Unknown recipe: {name!r}",
            hint=f"Available recipes: {', '.join(sorted(RECIPES))}.",
            details={"recipes": sorted(RECIPES)},
        ) from None
    params = dict(recipe.params)
    if overrides:
        unknown = sorted(set(overrides) - set(params))
        if unknown:
            raise InvalidArgument(
                f"Unknown recipe parameter(s): {', '.join(unknown)}",
                hint=f"{name} accepts: {', '.join(sorted(params))}.",
            )
        for key, value in overrides.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidArgument(
                    f"Recipe parameter {key!r} must be a number",
                    details={"parameter": key, "value": value},
                )
            if value <= 0:
                raise InvalidArgument(
                    f"Recipe parameter {key!r} must be positive",
                    details={"parameter": key, "value": value},
                )
            params[key] = float(value)
    return params


def _constraints(name: str, p: dict[str, float]) -> None:
    if name == "bracket":
        if p["hole_d"] * 3 >= min(p["length"], p["width"]):
            raise InvalidArgument("hole_d is too large for this bracket")
        if 2 * p["hole_inset"] >= min(p["length"], p["width"]):
            raise InvalidArgument("hole_inset must leave room for the holes")
    elif name == "spacer":
        if p["inner_d"] >= p["outer_d"]:
            raise InvalidArgument("inner_d must be smaller than outer_d")
    elif name == "enclosure":
        if 2 * p["wall"] >= min(p["length"], p["width"]):
            raise InvalidArgument("wall is too thick for this enclosure")
        if p["floor"] >= p["height"]:
            raise InvalidArgument("floor must be lower than height")
    elif name == "adapter_bushing":
        if p["bore_d"] >= p["outer_d"]:
            raise InvalidArgument("bore_d must be smaller than outer_d")
        if p["counterbore_d"] >= p["flange_d"] or p["counterbore_d"] <= p["bore_d"]:
            raise InvalidArgument("counterbore_d must be between bore_d and flange_d")
        if p["counterbore_depth"] >= p["length"]:
            raise InvalidArgument("counterbore_depth must be shorter than length")
    elif name == "calibration" and (
        p["tower_length"] > p["length"] or p["tower_width"] > p["width"]
    ):
        raise InvalidArgument("tower must fit on the base")
    elif name == "knob":
        if p["chamfer"] * 2 >= min(p["height"], p["diameter"]):
            raise InvalidArgument("chamfer is too large for this knob")
        if p["shaft_d"] >= p["diameter"] / 2:
            raise InvalidArgument("shaft_d must be well below diameter")
    elif name == "cable_clip":
        if p["cable_d"] >= p["width"] - 2.0:
            raise InvalidArgument("cable_d leaves no side wall; widen the clip")
        if 0.75 * p["cable_d"] >= p["height"] / 2:
            raise InvalidArgument("cable_d is too large for this height")
        if p["slot"] >= p["height"]:
            raise InvalidArgument("slot must be shorter than height")
    elif name == "rounded_tray":
        if 2 * p["wall"] >= min(p["length"], p["width"]):
            raise InvalidArgument("wall is too thick for this tray")
        if p["floor"] >= p["height"]:
            raise InvalidArgument("floor must be lower than height")
        if p["radius"] * 2 >= min(p["length"], p["width"]):
            raise InvalidArgument("radius must be smaller than half the short side")


def catalog_summary() -> str:
    """One line naming every recipe and its engine, for tool descriptions.

    Generated rather than written out: a hardcoded list in a tool description is
    exactly the kind of text that goes stale the next time a recipe is added.
    """

    grouped: dict[str, list[str]] = {engine: [] for engine in ENGINES}
    for recipe in RECIPES.values():
        grouped.setdefault(recipe.engine, []).append(recipe.name)
    parts = [f"{', '.join(sorted(names))} ({engine})" for engine, names in grouped.items() if names]
    return f"{len(RECIPES)} recipes — " + "; ".join(parts)


def list_recipes() -> dict[str, Any]:
    return {
        "ok": True,
        "writes_performed": False,
        "recipes": [
            {
                "name": recipe.name,
                "title": recipe.title,
                "description": recipe.description,
                "engine": recipe.engine,
                "params": recipe.params,
            }
            for recipe in RECIPES.values()
        ],
        "hint": (
            'Call recipe(action="render", name=..., params=...) for a script plus a suggested spec. '
            "engine='cad' scripts go to model_write + model_build; "
            "engine='blender' scripts go to blender_scene(action='build')."
        ),
    }


def _render_hint(engine: str) -> str:
    if engine == "blender":
        return (
            "Review the script, then call blender_scene(action='build', script=..., "
            "confirm='BLENDER <name>'). The spec is a starting point: adjust "
            "tolerances to the real requirement."
        )
    return (
        "Review the script, then call model_write(script=..., spec=...) and model_build. "
        "The spec is a starting point: adjust tolerances to the real requirement."
    )


def render_recipe(name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise InvalidArgument("recipe name must be a non-empty string")
    key = name.strip().lower()
    merged = _validate(key, params)
    _constraints(key, merged)
    recipe = RECIPES[key]
    script, spec = recipe.build(merged)
    checker = check_blender_script if recipe.engine == "blender" else check_script
    report = summarise(checker(script))
    if not report["ok"]:
        raise InvalidArgument(
            f"Recipe {name!r} generated a script that fails policy checks",
            details={"checks": report},
        )
    return {
        "ok": True,
        "writes_performed": False,
        "name": recipe.name,
        "engine": recipe.engine,
        "params": merged,
        "script": script,
        "spec": spec,
        "checks": report,
        "hint": _render_hint(recipe.engine),
    }


__all__ = ["ENGINES", "RECIPES", "Recipe", "catalog_summary", "list_recipes", "render_recipe"]
