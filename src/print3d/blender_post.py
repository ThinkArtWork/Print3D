"""Finishing pass that runs inside Blender after the user's scene script.

Print3D appends this file to the same ``blender -b --factory-startup`` process
that ran the scene, so the scene is still in memory: the STL, GLB, preview
renders and ``scene.blend`` all describe the same geometry, and nothing is
re-imported.

It is also the image-to-3D review path: with ``import_stl`` set, no scene script
runs at all and the stored ``model.stl`` is loaded into an empty scene before
the same render setup is applied.

The host supplies everything through the environment:

``PRINT3D_BLENDER_OUT``
    Directory that receives ``model.stl``, ``model.glb`` and the PNG renders.
``PRINT3D_BLENDER_OPTIONS``
    JSON from :mod:`print3d.render`: ``export``, ``save_blend``, ``import_stl``
    and the ``render`` block (mode, views, size, samples, engine, frames).

Exactly one ``PRINT3D_BLENDER_RESULT {json}`` line is printed.  A render failure
is reported inside it and does not fail the build; an export failure is too, but
exits non-zero because the revision has no model to review.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import sys
import time
from typing import Any

import bpy
from mathutils import Vector

RESULT_PREFIX = "PRINT3D_BLENDER_RESULT "
CLAY_COLOR = (0.78, 0.74, 0.68, 1.0)

#: Model-space directions the camera sits on, and the lenses used.
VIEW_DIRECTIONS = {
    "iso": Vector((1.0, -1.15, 0.85)),
    "front": Vector((0.0, -1.0, 0.0)),
    "top": Vector((0.0, 0.0, 1.0)),
    "right": Vector((1.0, 0.0, 0.0)),
}
ORTHO_ROTATIONS = {
    "front": (math.pi / 2.0, 0.0, 0.0),
    "right": (math.pi / 2.0, 0.0, math.pi / 2.0),
    "top": (0.0, 0.0, 0.0),
}
ORTHO_VIEWS = frozenset(ORTHO_ROTATIONS)


# --- inputs -----------------------------------------------------------------


def read_options() -> dict:
    raw = os.environ.get("PRINT3D_BLENDER_OPTIONS") or "{}"
    try:
        options = json.loads(raw)
    except json.JSONDecodeError:
        options = {}
    return options if isinstance(options, dict) else {}


def mesh_objects() -> list:
    """Every mesh object in the scene, in view-layer order."""

    return [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]


def import_stl(path: str) -> list:
    """Load an STL in millimetres into the (otherwise empty) scene.

    This finishing path uses one Blender unit per millimetre: the scene scripts,
    ``scene_facts`` and the STL/GLB export all share that convention.  Scaling
    the import to metres here would make a 20 mm part report 0.02 mm and export
    a 1000x-too-small mesh.
    """

    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=path, global_scale=1.0)
    return [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]


# --- mesh repair ------------------------------------------------------------


def _edge_counts(bm: Any) -> tuple[int, int]:
    boundary = sum(1 for edge in bm.edges if edge.is_boundary)
    nonmanifold = sum(1 for edge in bm.edges if not edge.is_manifold)
    return boundary, nonmanifold


def repair_meshes(objects: list[Any]) -> list[dict]:
    """Merge doubles, fix normals and fill holes on the exported geometry.

    Modifiers are applied first, so the repair acts on the same triangles the
    STL/GLB export would write.  The before/after edge counts are reported in
    ``facts.repair``; a repair that leaves open edges still fails the host's
    watertight gate.
    """

    import bmesh

    summary: list[dict] = []
    for obj in objects:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        with contextlib.suppress(Exception):  # conversion is best-effort
            bpy.ops.object.convert(target="MESH")

        mesh = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            before = _edge_counts(bm)
            bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            filled = False
            boundary = [edge for edge in bm.edges if edge.is_boundary]
            if boundary:
                try:
                    bmesh.ops.holes_fill(bm, edges=boundary, sides=0)
                    filled = True
                except Exception:  # non-planar holes stay open rather than being forced
                    filled = False
            after = _edge_counts(bm)
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()
        summary.append(
            {
                "object": obj.name,
                "boundary_before": before[0],
                "boundary_after": after[0],
                "nonmanifold_before": before[1],
                "nonmanifold_after": after[1],
                "filled": filled,
            }
        )
    bpy.ops.object.select_all(action="DESELECT")
    return summary


# --- scene facts ------------------------------------------------------------


def bounds(objects: list) -> tuple[Vector, Vector]:
    """World-space bounding box over evaluated meshes (modifiers applied)."""

    depsgraph = bpy.context.evaluated_depsgraph_get()
    points: list[Vector] = []
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        for corner in evaluated.bound_box:
            points.append(evaluated.matrix_world @ Vector(corner))
    if not points:
        return Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.0))
    low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    return low, high


def scene_facts(objects: list[Any], low: Vector, high: Vector) -> dict:
    """What the agent needs to reason about units, scale and object count.

    Counts are taken from the evaluated mesh, i.e. after modifiers, because that
    is what the STL export writes.
    """

    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    items: list[dict] = []
    vertices = polygons = 0
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            verts, faces = len(mesh.vertices), len(mesh.polygons)
        finally:
            evaluated.to_mesh_clear()
        vertices += verts
        polygons += faces
        items.append(
            {
                "name": obj.name,
                "vertices": verts,
                "polygons": faces,
                "size_mm": [_round(value) for value in evaluated.dimensions],
                "location_mm": [_round(value) for value in evaluated.location],
                "materials": sum(1 for slot in obj.material_slots if slot.material),
                "modifiers": [modifier.type for modifier in obj.modifiers],
                "visible": not obj.hide_render,
            }
        )
    size = high - low
    return {
        "objects": items,
        "object_count": len(items),
        "vertices": vertices,
        "polygons": polygons,
        "bounds_mm": {
            "min": [_round(value) for value in low],
            "max": [_round(value) for value in high],
            "size": [_round(value) for value in size],
        },
        "unit_scale": scene.unit_settings.scale_length,
        "unit_system": scene.unit_settings.system,
    }


def scene_warnings(objects: list[Any], facts: dict) -> list[str]:
    """Problems worth saying out loud before anyone opens the preview."""

    warnings: list[str] = []
    if not objects:
        return ["no_mesh"]
    if not facts["polygons"]:
        warnings.append("empty_mesh")
    if any(obj.hide_render for obj in objects):
        warnings.append("hidden_objects_exported")
    lowest = facts["bounds_mm"]["min"][2]
    if lowest < -0.5:
        warnings.append("below_bed")
    span = max(facts["bounds_mm"]["size"])
    if span > 10_000 or span < 0.5:
        warnings.append("unexpected_scale")
    return warnings


# --- export -----------------------------------------------------------------


def export_meshes(objects: list, directory: str) -> dict:
    """Write model.stl and model.glb for exactly ``objects``.

    Selection is the normal path.  Some scenes cannot be selected (hidden or
    excluded objects); those fall back to the whole scene, which is safe here
    because this runs before the lights, camera and ground are added.
    """

    for obj in bpy.context.view_layer.objects:
        try:
            obj.select_set(False)
        except RuntimeError:
            continue
    selected: list = []
    for obj in objects:
        try:
            obj.select_set(True)
            selected.append(obj)
        except RuntimeError:
            continue
    use_selection = len(selected) == len(objects)
    if selected:
        bpy.context.view_layer.objects.active = selected[0]

    stl_path = os.path.join(directory, "model.stl")
    bpy.ops.wm.stl_export(
        filepath=stl_path,
        export_selected_objects=use_selection,
        apply_modifiers=True,
    )
    exported = {"objects": len(objects), "stl": os.path.basename(stl_path), "glb": ""}
    glb_path = os.path.join(directory, "model.glb")
    try:
        bpy.ops.export_scene.gltf(
            filepath=glb_path,
            export_format="GLB",
            use_selection=use_selection,
        )
    except Exception as exc:  # glTF is a convenience artifact, not the deliverable
        print(f"PRINT3D_BLENDER_WARNING glTF export failed: {exc}", file=sys.stderr)
    else:
        exported["glb"] = os.path.basename(glb_path)
    return exported


def save_blend(directory: str) -> str:
    """Keep the finished scene (camera + lights included) next to the mesh."""

    path = os.path.join(directory, "scene.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    return os.path.basename(path)


# --- materials, lights, camera ---------------------------------------------


def clay_material() -> object:
    """One neutral studio clay, so untextured bpy scenes read as solid form."""

    material = bpy.data.materials.new("Print3D Clay")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    principled = nodes.get("Principled BSDF")
    if principled is not None:
        principled.inputs["Base Color"].default_value = CLAY_COLOR
        principled.inputs["Roughness"].default_value = 0.42
        principled.inputs["Metallic"].default_value = 0.0
        for name, value in (("Specular IOR Level", 0.5), ("Specular", 0.5)):
            if name in principled.inputs:
                principled.inputs[name].default_value = value
                break
    return material


def apply_clay(objects: list) -> None:
    """Only fill empty material slots; a scene that painted itself is kept."""

    material = None
    for obj in objects:
        if any(slot.material for slot in obj.material_slots):
            continue
        if material is None:
            material = clay_material()
        obj.data.materials.append(material)


def add_light(
    scene: Any, name: str, position: Vector, target: Vector, gain: float, color: tuple, size: float
) -> None:
    """Area light aimed at ``target``, with power tied to its distance.

    An object modelled at 20 mm and the same object at 20 m should not need
    different light energies; ``power = gain * distance**2`` keeps the
    illuminance at the subject identical, and Cycles' falloff does the rest.
    """

    offset = position - target
    data = bpy.data.lights.new(name, type="AREA")
    data.shape = "DISK"
    data.size = size
    data.color = color
    data.energy = gain * offset.length_squared
    light = bpy.data.objects.new(name, data)
    light.location = position
    light.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(light)


def studio(scene: Any, center: Vector, radius: float, ground_z: float) -> str:
    """World, three lights and a shadow catcher.  Returns the render engine."""

    world = bpy.data.worlds.new("Print3D World")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs[0].default_value = (0.045, 0.045, 0.055, 1.0)
        background.inputs[1].default_value = 0.6
    scene.world = world

    distance = max(radius, 1e-6) * 3.0
    for name, direction, gain, color, scale in (
        ("Print3D Key", Vector((1.0, -0.8, 1.3)), 2.0, (1.0, 0.86, 0.72), 1.8),
        ("Print3D Rim", Vector((-1.0, 1.0, 0.8)), 5.0, (0.60, 0.76, 1.0), 1.2),
        ("Print3D Fill", Vector((-1.0, -0.7, 0.25)), 0.35, (0.86, 0.90, 1.0), 2.4),
    ):
        position = center + direction.normalized() * distance
        add_light(scene, name, position, center, gain, color, radius * scale)

    engine = set_engine(scene)
    if engine == "CYCLES":
        bpy.ops.mesh.primitive_plane_add(
            size=max(radius, 1e-6) * 8.0,
            location=(center.x, center.y, ground_z - radius * 0.002),
        )
        plane = bpy.context.object
        plane.name = "Print3D Ground"
        if hasattr(plane, "is_shadow_catcher"):
            plane.is_shadow_catcher = True
    return engine


def set_engine(scene: Any, requested: str = "CYCLES") -> str:
    """Select Cycles (the default) or EEVEE.

    Addon engines such as Cycles do not appear in the static enum of
    ``scene.render.engine``, so assign first and read back what Blender set.
    """

    available = {item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items}
    fallback = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in available else "BLENDER_EEVEE"
    candidates = [fallback] if requested.upper() == "EEVEE" else ["CYCLES", fallback]
    for target in candidates:
        try:
            scene.render.engine = target
        except TypeError:
            continue
        if str(scene.render.engine) == target:
            return target
    return str(scene.render.engine)


def configure_render(scene: Any, options: dict, engine: str) -> None:
    scene.render.resolution_x = int(options.get("width") or 400)
    scene.render.resolution_y = int(options.get("height") or 300)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    samples = int(options.get("samples") or 16)
    if engine == "CYCLES":
        scene.cycles.samples = samples
        scene.cycles.use_adaptive_sampling = True
        with contextlib.suppress(AttributeError):
            scene.cycles.use_denoising = True
    elif hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = samples
    with contextlib.suppress(AttributeError, TypeError):
        scene.view_settings.view_transform = "AgX"
    with contextlib.suppress(AttributeError, TypeError):
        scene.view_settings.exposure = -0.2


def add_camera(scene: Any) -> Any:
    data = bpy.data.cameras.new("Print3D Camera")
    camera = bpy.data.objects.new("Print3D Camera", data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    data.sensor_width = 36.0
    return camera


def place_camera(
    camera: Any,
    direction: Vector,
    center: Vector,
    radius: float,
    corners: list,
    *,
    ortho: bool = False,
    rotation: tuple | None = None,
) -> None:
    """Frame the bounding box from ``direction``: ortho for axis views, 70 mm iso.

    The frustum is fitted to the projected bbox corners rather than to the
    bounding sphere, so wide-but-flat parts are not pushed to the edge.
    """

    direction = direction.normalized()
    data = camera.data
    data.clip_start = max(radius * 1e-3, 1e-5)
    data.clip_end = max(radius * 200.0, 1.0)
    data.lens = 70.0

    if ortho and rotation is not None:
        camera.rotation_euler = rotation
        camera.location = center + direction * max(radius * 4.0, 1e-6)
        axes = camera.rotation_euler.to_matrix()
        right = axes @ Vector((1.0, 0.0, 0.0))
        up = axes @ Vector((0.0, 1.0, 0.0))
        offsets = [(corner - center) for corner in corners]
        xs = [offset.dot(right) for offset in offsets]
        ys = [offset.dot(up) for offset in offsets]
        aspect = bpy.context.scene.render.resolution_x / max(
            bpy.context.scene.render.resolution_y, 1
        )
        data.type = "ORTHO"
        data.ortho_scale = max(max(xs) - min(xs), (max(ys) - min(ys)) * aspect, radius * 0.1) * 1.12
        shift = right * ((max(xs) + min(xs)) / 2.0) + up * ((max(ys) + min(ys)) / 2.0)
        camera.location -= shift
        return

    data.type = "PERSP"
    half_angle = math.atan(
        math.tan(data.angle / 2.0)
        / max(
            bpy.context.scene.render.resolution_x / max(bpy.context.scene.render.resolution_y, 1),
            1e-6,
        )
    )
    distance = max(radius / max(math.sin(half_angle), 1e-6) * 1.2, radius * 2.0)
    camera.location = center + direction * distance
    camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()


# --- render -----------------------------------------------------------------


def render_views(
    options: dict, directory: str, center: Vector, radius: float, corners: list
) -> dict:
    scene = bpy.context.scene
    engine = studio(scene, center, radius, corners_min_z(corners))
    configure_render(scene, options, engine)
    camera = add_camera(scene)
    mode = str(options.get("mode") or "views")

    started = time.monotonic()
    shots: list[dict] = []
    if mode == "turntable":
        frames = max(int(options.get("turntable_frames") or 8), 2)
        for index in range(frames):
            angle = 2.0 * math.pi * index / frames
            direction = Vector((math.cos(angle), math.sin(angle), 0.42))
            place_camera(camera, direction, center, radius, corners)
            shots.append(_shoot(scene, directory, f"turntable_{index + 1:02d}.png"))
    else:
        for view in options.get("views") or ["iso"]:
            direction = VIEW_DIRECTIONS.get(view, VIEW_DIRECTIONS["iso"])
            place_camera(
                camera,
                direction,
                center,
                radius,
                corners,
                ortho=view in ORTHO_VIEWS,
                rotation=ORTHO_ROTATIONS.get(view),
            )
            shots.append(_shoot(scene, directory, f"render_{view}.png"))
    return {
        "mode": mode,
        "engine": engine,
        "width": scene.render.resolution_x,
        "height": scene.render.resolution_y,
        "samples": options.get("samples"),
        "seconds": round(time.monotonic() - started, 2),
        "images": shots,
    }


def corners_min_z(corners: list) -> float:
    return min(corner.z for corner in corners) if corners else 0.0


def _shoot(scene: Any, directory: str, name: str) -> dict:
    path = os.path.join(directory, name)
    scene.render.filepath = path
    started = time.monotonic()
    bpy.ops.render.render(write_still=True)
    return {
        "file": name,
        "seconds": round(time.monotonic() - started, 2),
        "bytes": os.path.getsize(path) if os.path.exists(path) else 0,
    }


# --- entry point ------------------------------------------------------------


def _round(value: float) -> float:
    return round(float(value), 3) + 0.0


def corners_of(low: Vector, high: Vector) -> list[Vector]:
    return [
        Vector((x, y, z)) for x in (low.x, high.x) for y in (low.y, high.y) for z in (low.z, high.z)
    ]


def main() -> None:
    options = read_options()
    directory = os.environ["PRINT3D_BLENDER_OUT"]
    started = time.monotonic()
    result: dict = {"version": bpy.app.version_string, "render": None, "export": None, "blend": ""}

    imported = options.get("import_stl")
    objects = import_stl(imported) if imported else mesh_objects()
    if not objects:
        raise RuntimeError("The scene has no MESH objects to export")

    repair_summary = None
    repair_error = None
    if not imported and options.get("repair", True):
        try:
            repair_summary = repair_meshes(objects)
            result["repair"] = repair_summary
        except Exception as exc:
            repair_error = f"{type(exc).__name__}: {exc}"

    apply_clay(objects)
    low, high = bounds(objects)
    center = (low + high) / 2.0
    radius = max((high - low).length / 2.0, 1e-3)
    corners = corners_of(low, high)
    facts = scene_facts(objects, low, high)
    if repair_summary is not None:
        facts["repair"] = repair_summary
        facts["geometry_state"] = "repaired"
    elif repair_error is not None:
        facts["geometry_state"] = "repair_failed"
    elif imported:
        facts["geometry_state"] = "imported"
    else:
        facts["geometry_state"] = "original"
    warnings = scene_warnings(objects, facts)
    if repair_summary is not None:
        if any(item["boundary_after"] or item["nonmanifold_after"] for item in repair_summary):
            warnings.append("repair_incomplete")
    elif repair_error is not None:
        warnings.append(f"repair_failed: {repair_error}")
    result["facts"] = facts

    if options.get("export", True):
        result["export"] = export_meshes(objects, directory)
    if options.get("save_blend", True):
        try:
            result["blend"] = save_blend(directory)
        except Exception as exc:
            warnings.append(f"blend_save_failed: {exc}")

    render_options = options.get("render") or {}
    if str(render_options.get("mode") or "none") != "none":
        try:
            rendered = render_views(render_options, directory, center, radius, corners)
            result["render"] = rendered
            wanted = str(render_options.get("engine") or "CYCLES").upper()
            if wanted != "EEVEE" and rendered.get("engine") != "CYCLES":
                warnings.append("render_engine_fallback")
        except Exception as exc:  # a render must never lose a good mesh
            result["render"] = {"error": f"{type(exc).__name__}: {exc}"}
            warnings.append("render_failed")

    result["warnings"] = warnings
    result["seconds"] = round(time.monotonic() - started, 2)
    print(RESULT_PREFIX + json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # print the marker first: the host reads it on failure
        print(RESULT_PREFIX + json.dumps({"error": f"{type(exc).__name__}: {exc}", "export": None}))
        raise
