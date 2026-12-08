#!/usr/bin/env python3
"""Procedural three-storey Chinese pavilion for the Print3D 0.4.2 release video.

Run with Blender:
  /Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup \
    --python build_temple.py -- --preview

The script only writes temple.blend and PNG files beside this script. It uses no
external images, add-ons, network resources, printing tools, or MCP services.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


OUT_DIR = Path(__file__).resolve().parent
TAU = math.tau


# ---------------------------------------------------------------------------
# Small mesh batching helpers
# ---------------------------------------------------------------------------


class MeshBatch:
    def __init__(self, name: str, bevel: float = 0.0):
        self.name = name
        self.bevel = bevel
        self.verts: list[tuple[float, float, float]] = []
        self.faces: list[tuple[int, ...]] = []
        self.smooth: list[bool] = []

    def vertex(self, p) -> int:
        self.verts.append(tuple(p))
        return len(self.verts) - 1

    def face(self, indices, smooth: bool = False):
        self.faces.append(tuple(indices))
        self.smooth.append(smooth)

    def box(self, center, size, basis=None):
        c = Vector(center)
        sx, sy, sz = (v * 0.5 for v in size)
        if basis is None:
            ax, ay, az = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))
        else:
            ax, ay, az = (Vector(v).normalized() for v in basis)

        base = len(self.verts)
        for x, y, z in (
            (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
            (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1),
        ):
            p = c + ax * (x * sx) + ay * (y * sy) + az * (z * sz)
            self.vertex(p)

        for face in (
            (0, 3, 2, 1), (4, 5, 6, 7),
            (0, 1, 5, 4), (1, 2, 6, 5),
            (2, 3, 7, 6), (3, 0, 4, 7),
        ):
            self.face([base + i for i in face], False)

    def cylinder(self, p1, p2, radius, radius2=None, sides=12, smooth=True):
        a, b = Vector(p1), Vector(p2)
        axis = b - a
        if axis.length < 1e-7:
            return
        axis.normalize()
        reference = Vector((0, 0, 1))
        if abs(axis.dot(reference)) > 0.92:
            reference = Vector((1, 0, 0))
        u = axis.cross(reference).normalized()
        v = axis.cross(u).normalized()
        r2 = radius if radius2 is None else radius2

        bottom, top = [], []
        for i in range(sides):
            angle = TAU * i / sides
            radial = u * math.cos(angle) + v * math.sin(angle)
            bottom.append(self.vertex(a + radial * radius))
            top.append(self.vertex(b + radial * r2))

        for i in range(sides):
            j = (i + 1) % sides
            self.face((bottom[i], bottom[j], top[j], top[i]), smooth)
        self.face(tuple(reversed(bottom)), False)
        self.face(tuple(top), False)

    def tube(self, points, radius, sides=6, radii=None, caps=True):
        pts = [Vector(p) for p in points]
        if len(pts) < 2:
            return
        rings = []
        previous_u = None
        for i, p in enumerate(pts):
            if i == 0:
                tangent = (pts[1] - pts[0]).normalized()
            elif i == len(pts) - 1:
                tangent = (pts[-1] - pts[-2]).normalized()
            else:
                tangent = (pts[i + 1] - pts[i - 1]).normalized()

            reference = Vector((0, 0, 1))
            if abs(tangent.dot(reference)) > 0.9:
                reference = Vector((1, 0, 0))
            u = tangent.cross(reference).normalized()
            if previous_u is not None and u.dot(previous_u) < 0:
                u.negate()
            v = tangent.cross(u).normalized()
            previous_u = u
            r = radii[i] if radii is not None else radius
            ring = []
            for j in range(sides):
                angle = TAU * j / sides
                ring.append(self.vertex(
                    p + u * (math.cos(angle) * r) + v * (math.sin(angle) * r)
                ))
            rings.append(ring)

        for i in range(len(rings) - 1):
            for j in range(sides):
                k = (j + 1) % sides
                self.face((rings[i][j], rings[i][k], rings[i + 1][k], rings[i + 1][j]), True)
        if caps:
            self.face(tuple(reversed(rings[0])), False)
            self.face(tuple(rings[-1]), False)

    def sphere(self, center, scale, segments=12, rings=7):
        c = Vector(center)
        rx, ry, rz = scale
        top = self.vertex(c + Vector((0, 0, rz)))
        ring_ids = []
        for i in range(1, rings):
            phi = math.pi * i / rings
            row = []
            for j in range(segments):
                theta = TAU * j / segments
                row.append(self.vertex(c + Vector((
                    rx * math.sin(phi) * math.cos(theta),
                    ry * math.sin(phi) * math.sin(theta),
                    rz * math.cos(phi),
                ))))
            ring_ids.append(row)
        bottom = self.vertex(c - Vector((0, 0, rz)))

        first = ring_ids[0]
        for j in range(segments):
            k = (j + 1) % segments
            self.face((top, first[j], first[k]), True)
        for i in range(len(ring_ids) - 1):
            row_a, row_b = ring_ids[i], ring_ids[i + 1]
            for j in range(segments):
                k = (j + 1) % segments
                self.face((row_a[j], row_b[j], row_b[k], row_a[k]), True)
        last = ring_ids[-1]
        for j in range(segments):
            k = (j + 1) % segments
            self.face((bottom, last[k], last[j]), True)

    def finish(self, collection, material):
        if not self.verts:
            return None
        mesh = bpy.data.meshes.new(self.name + "-mesh")
        mesh.from_pydata(self.verts, [], self.faces)
        mesh.materials.append(material)
        for poly, smooth in zip(mesh.polygons, self.smooth):
            poly.use_smooth = smooth
        mesh.update()
        obj = bpy.data.objects.new(self.name, mesh)
        collection.objects.link(obj)
        if self.bevel > 0:
            mod = obj.modifiers.new("small edge softening", 'BEVEL')
            mod.width = self.bevel
            mod.segments = 2
            mod.limit_method = 'ANGLE'
            mod.angle_limit = math.radians(38)
            mod.harden_normals = True
        return obj


class Architecture:
    def __init__(self, collection):
        self.collection = collection
        self.builders = {}
        self.materials = {}

    def batch(self, key, bevel=0.0):
        if key not in self.builders:
            self.builders[key] = MeshBatch(key, bevel)
        return self.builders[key]

    def box(self, key, center, size, bevel=0.0, basis=None):
        self.batch(key, bevel).box(center, size, basis)

    def cyl(self, key, p1, p2, radius, radius2=None, sides=12):
        self.batch(key).cylinder(p1, p2, radius, radius2, sides)

    def tube(self, key, points, radius, sides=6, radii=None):
        self.batch(key).tube(points, radius, sides, radii)

    def sphere(self, key, center, scale, segments=12, rings=7):
        self.batch(key).sphere(center, scale, segments, rings)

    def beam(self, key, p1, p2, width, depth=None, bevel=0.0):
        """Rectangular beam whose local Z axis runs from p1 to p2."""
        a, b = Vector(p1), Vector(p2)
        direction = b - a
        if direction.length < 1e-6:
            return
        direction.normalize()
        reference = Vector((1, 0, 0))
        if abs(direction.dot(reference)) > 0.92:
            reference = Vector((0, 1, 0))
        ax = (reference - direction * reference.dot(direction)).normalized()
        ay = direction.cross(ax).normalized()
        self.box(key, (a + b) * 0.5,
                 (width, depth if depth is not None else width, (b - a).length),
                 bevel, (ax, ay, direction))

    def finish(self):
        objects = []
        for key, builder in self.builders.items():
            obj = builder.finish(self.collection, self.materials[key])
            if obj:
                objects.append(obj)
        return objects


# ---------------------------------------------------------------------------
# Materials: all procedural, no image textures
# ---------------------------------------------------------------------------


def set_input(node, name, value):
    socket = node.inputs.get(name)
    if socket is not None:
        socket.default_value = value


def make_material(name, color, roughness=0.5, metallic=0.0,
                  variation=None, bump=0.0, emission=None):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    set_input(bsdf, "Base Color", (*color, 1.0))
    set_input(bsdf, "Roughness", roughness)
    set_input(bsdf, "Metallic", metallic)

    if variation is not None:
        geometry = nodes.new("ShaderNodeNewGeometry")
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = variation[0]
        noise.inputs["Detail"].default_value = 3.0
        noise.inputs["Roughness"].default_value = 0.65
        ramp = nodes.new("ShaderNodeValToRGB")
        dark = tuple(max(0.0, c * variation[1]) for c in color)
        light = tuple(min(1.0, c * variation[2] + 0.008) for c in color)
        ramp.color_ramp.elements[0].position = 0.22
        ramp.color_ramp.elements[0].color = (*dark, 1.0)
        ramp.color_ramp.elements[1].position = 0.78
        ramp.color_ramp.elements[1].color = (*light, 1.0)
        links.new(geometry.outputs["Position"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        if bump > 0:
            bump_node = nodes.new("ShaderNodeBump")
            bump_node.inputs["Strength"].default_value = bump
            bump_node.inputs["Distance"].default_value = 0.055
            links.new(noise.outputs["Fac"], bump_node.inputs["Height"])
            links.new(bump_node.outputs["Normal"], bsdf.inputs["Normal"])

    if emission is not None:
        set_input(bsdf, "Emission Color", (*emission[0], 1.0))
        set_input(bsdf, "Emission Strength", emission[1])
    return mat


def create_materials(arch: Architecture):
    specs = {
        "stone": ((0.48, 0.45, 0.39), 0.77, 0.0, (3.4, 0.76, 1.18), 0.19),
        "stone_trim": ((0.62, 0.58, 0.49), 0.7, 0.0, (4.2, 0.83, 1.12), 0.12),
        "joint": ((0.16, 0.17, 0.17), 0.9, 0.0, None, 0.0),
        "red": ((0.34, 0.035, 0.025), 0.36, 0.0, (4.0, 0.72, 1.25), 0.06),
        "red_dark": ((0.16, 0.018, 0.014), 0.48, 0.0, (4.5, 0.75, 1.18), 0.05),
        "wood": ((0.43, 0.22, 0.085), 0.43, 0.0, (3.0, 0.72, 1.28), 0.08),
        "wood_dark": ((0.16, 0.075, 0.035), 0.5, 0.0, (5.0, 0.75, 1.2), 0.06),
        "teal": ((0.055, 0.19, 0.18), 0.43, 0.05, (5.0, 0.75, 1.2), 0.04),
        "roof": ((0.075, 0.09, 0.095), 0.48, 0.08, (5.5, 0.66, 1.3), 0.16),
        "tile": ((0.12, 0.14, 0.145), 0.4, 0.1, (8.0, 0.8, 1.2), 0.1),
        "ridge": ((0.19, 0.205, 0.2), 0.37, 0.12, (6.0, 0.8, 1.2), 0.06),
        "gold": ((0.48, 0.29, 0.09), 0.3, 0.72, None, 0.0),
        "interior": ((0.012, 0.009, 0.008), 0.95, 0.0, None, 0.0),
        "ground": ((0.018, 0.024, 0.032), 0.38, 0.18, (1.2, 0.6, 1.35), 0.08),
    }
    for key, (color, rough, metal, variation, bump) in specs.items():
        arch.materials[key] = make_material(
            key + "-material", color, rough, metal, variation, bump
        )
    arch.materials["window"] = make_material(
        "warm lattice glow", (0.34, 0.15, 0.045), 0.55, 0.0,
        variation=None, emission=((1.0, 0.43, 0.13), 0.75),
    )


# ---------------------------------------------------------------------------
# Platform, stairs and balustrades
# ---------------------------------------------------------------------------


def railing(arch, p1, p2, z, style="wood", spacing=1.5):
    a, b = Vector((p1[0], p1[1], z)), Vector((p2[0], p2[1], z))
    delta = b - a
    length = delta.length
    if length < 0.2:
        return
    direction = delta.normalized()
    normal = Vector((-direction.y, direction.x, 0))
    ax, ay, az = direction, normal, Vector((0, 0, 1))
    bays = max(1, math.ceil(length / spacing))
    bay = length / bays
    is_stone = style == "stone"
    post_size = 0.25 if is_stone else 0.17
    post_h = 1.0 if is_stone else 0.86
    main = "stone_trim" if is_stone else "wood"
    detail = "stone" if is_stone else "wood"
    dark = "joint" if is_stone else "wood_dark"

    arch.box(main, (a + b) * 0.5 + Vector((0, 0, 0.18)),
             (length, 0.16 if is_stone else 0.13, 0.13), 0.012, (ax, ay, az))
    arch.box(main, (a + b) * 0.5 + Vector((0, 0, 0.82 if is_stone else 0.73)),
             (length, 0.25 if is_stone else 0.21, 0.16), 0.018, (ax, ay, az))

    for i in range(bays + 1):
        p = a + direction * (bay * i)
        arch.box(main, p + Vector((0, 0, post_h * 0.5)),
                 (post_size, post_size, post_h), 0.018, (ax, ay, az))
        arch.box(detail, p + Vector((0, 0, 0.10)),
                 (post_size * 1.35, post_size * 1.35, 0.16), 0.012, (ax, ay, az))
        arch.box(main, p + Vector((0, 0, post_h + 0.055)),
                 (post_size * 1.4, post_size * 1.4, 0.11), 0.018, (ax, ay, az))
        if is_stone:
            arch.sphere("stone_trim", p + Vector((0, 0, post_h + 0.18)),
                        (0.13, 0.13, 0.12), 10, 5)

    for i in range(bays):
        center = a + direction * (bay * (i + 0.5))
        clear = bay - post_size
        if is_stone:
            # Lower carved panel and three slender stone balusters.
            arch.box(detail, center + Vector((0, 0, 0.35)),
                     (clear, 0.12, 0.30), 0.014, (ax, ay, az))
            arch.box(main, center + Vector((0, 0, 0.35)),
                     (clear * 0.72, 0.145, 0.17), 0.008, (ax, ay, az))
            count = 3 if bay > 1.25 else 2
            for j in range(count):
                u = -clear * 0.36 + (clear * 0.72) * j / max(1, count - 1)
                p = center + direction * u
                arch.cyl(main, p + Vector((0, 0, 0.48)),
                         p + Vector((0, 0, 0.77)), 0.055, 0.075, 8)
        else:
            arch.box(dark, center + Vector((0, 0, 0.31)),
                     (clear, 0.09, 0.09), 0.006, (ax, ay, az))
            count = 4 if bay > 1.2 else 3
            for j in range(count):
                u = -clear * 0.40 + (clear * 0.80) * j / max(1, count - 1)
                p = center + direction * u
                arch.box(main, p + Vector((0, 0, 0.48)),
                         (0.065, 0.075, 0.48), 0.006, (ax, ay, az))
            # A restrained central diamond in each wooden railing bay.
            if clear > 0.7:
                zc = z + 0.51
                for sign in (-1, 1):
                    p1 = center + direction * (-clear * 0.20) + Vector((0, 0, 0.34))
                    p2 = center + direction * (sign * clear * 0.04) + Vector((0, 0, 0.57))
                    arch.beam(main, p1, p2, 0.038, 0.045)
                    p3 = center + direction * (sign * clear * 0.04) + Vector((0, 0, 0.57))
                    p4 = center + direction * (clear * 0.20) + Vector((0, 0, 0.34))
                    arch.beam(main, p3, p4, 0.038, 0.045)


def build_platform(arch):
    # Three receding stone courses, with projecting mouldings.
    arch.box("stone", (0, 0, 0.16), (19.4, 15.4, 0.32), 0.045)
    arch.box("stone_trim", (0, 0, 0.36), (19.65, 15.65, 0.14), 0.025)
    arch.box("stone", (0, 0, 0.62), (18.65, 14.65, 0.48), 0.035)
    arch.box("stone_trim", (0, 0, 0.88), (18.95, 14.95, 0.15), 0.022)
    arch.box("stone", (0, 0, 1.08), (17.85, 13.85, 0.30), 0.025)
    arch.box("stone_trim", (0, 0, 1.20), (18.15, 14.15, 0.14), 0.018)

    # Fine paving joints, constrained to the exposed perimeter and floor.
    for x in range(-8, 9, 2):
        arch.box("joint", (x, 0, 1.274), (0.018, 13.4, 0.008))
    for y in range(-6, 7, 2):
        arch.box("joint", (0, y, 1.275), (17.2, 0.018, 0.008))

    # Eight solid stone steps. The highest meets the platform at 1.27 m.
    step_count = 8
    rise = 1.27 / step_count
    tread = 0.43
    for i in range(step_count):
        h = rise * (i + 1)
        y = -10.30 + i * tread
        arch.box("stone", (0, y, h * 0.5), (5.55, tread + 0.025, h), 0.018)
        arch.box("stone_trim", (0, y - tread * 0.43, h - 0.025),
                 (5.62, 0.075, 0.055), 0.008)

    # Sloping stair cheek walls and handrails.
    for x in (-3.02, 3.02):
        arch.beam("stone", (x, -10.55, 0.38), (x, -6.88, 1.55), 0.40, 0.58)
        arch.beam("stone_trim", (x, -10.55, 0.78), (x, -6.88, 2.00), 0.30, 0.20)
        for i in (0, 2, 4, 6, 8):
            t = i / 8
            y = -10.35 + 3.42 * t
            z = 0.20 + 1.10 * t
            arch.box("stone_trim", (x, y, z + 0.53), (0.25, 0.25, 1.02), 0.018)
            arch.box("stone_trim", (x, y, z + 1.08), (0.35, 0.35, 0.12), 0.014)

    z = 1.27
    # Front balustrades stop at the central stair opening.
    railing(arch, (-8.62, -6.55), (-3.35, -6.55), z, "stone", 1.45)
    railing(arch, (3.35, -6.55), (8.62, -6.55), z, "stone", 1.45)
    railing(arch, (-8.62, 6.55), (8.62, 6.55), z, "stone", 1.45)
    railing(arch, (-8.62, -6.55), (-8.62, 6.55), z, "stone", 1.45)
    railing(arch, (8.62, -6.55), (8.62, 6.55), z, "stone", 1.45)


# ---------------------------------------------------------------------------
# Columns, facade panels, doors and lattice windows
# ---------------------------------------------------------------------------


def facade_basis(side):
    # tangent X outward Y is right handed: tangent cross outward = +Z.
    if side == "front":
        return Vector((-1, 0, 0)), Vector((0, -1, 0)), Vector((0, 0, 1))
    if side == "back":
        return Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))
    if side == "right":
        return Vector((0, -1, 0)), Vector((1, 0, 0)), Vector((0, 0, 1))
    return Vector((0, 1, 0)), Vector((-1, 0, 0)), Vector((0, 0, 1))


def facade_box(arch, origin, tangent, outward, u, v, z, size, key, bevel=0.0):
    center = origin + tangent * u + outward * v + Vector((0, 0, z))
    arch.box(key, center, size, bevel, (tangent, outward, Vector((0, 0, 1))))


def add_window(arch, origin, tangent, outward, u, floor_z, width, height,
               door=False):
    # origin lies on the wall plane; positive v is towards the viewer/outside.
    frame = "wood_dark"
    panel = "red_dark"
    if door:
        leaf_w = width * 0.48
        for sign in (-1, 1):
            uc = sign * width * 0.25
            facade_box(arch, origin, tangent, outward, u + uc, 0.035,
                       floor_z + height * 0.43,
                       (leaf_w, 0.12, height * 0.86), panel, 0.012)
            # Raised door panels and narrow stiles.
            for zc, hh in ((0.62, 0.82), (1.85, 1.15), (2.83, 0.48)):
                if zc < height - 0.1:
                    facade_box(arch, origin, tangent, outward, u + uc, 0.115,
                               floor_z + zc, (leaf_w * 0.72, 0.055, hh),
                               "red", 0.008)
            # Gilded studs, deliberately geometric rather than textual.
            for row in range(5):
                for col in range(2):
                    uu = u + uc + (-0.19 + col * 0.38) * leaf_w / 0.85
                    zz = floor_z + 0.55 + row * 0.43
                    p = origin + tangent * uu + outward * 0.17 + Vector((0, 0, zz))
                    arch.sphere("gold", p, (0.035, 0.025, 0.035), 8, 4)
        for sign in (-1, 1):
            p = (origin + tangent * (u + sign * 0.12) + outward * 0.20
                 + Vector((0, 0, floor_z + 1.45)))
            arch.tube("gold", [
                p + Vector((0, 0, 0.10)), p + outward * 0.055,
                p + Vector((0, 0, -0.10)) + outward * 0.055,
            ], 0.025, 6)
        # Large framed transom above the doors.
        transom_z = floor_z + height * 0.91
        facade_box(arch, origin, tangent, outward, u, 0.02, transom_z,
                   (width, 0.06, height * 0.16), "window")
        return

    lower_h = min(1.02, height * 0.31)
    upper_bottom = lower_h + 0.18
    upper_h = height - upper_bottom - 0.12

    facade_box(arch, origin, tangent, outward, u, 0.015,
               floor_z + lower_h * 0.5, (width, 0.12, lower_h), panel, 0.008)
    facade_box(arch, origin, tangent, outward, u, 0.09,
               floor_z + lower_h * 0.5, (width * 0.80, 0.055, lower_h * 0.66),
               "red", 0.006)
    facade_box(arch, origin, tangent, outward, u, 0.02,
               floor_z + upper_bottom + upper_h * 0.5,
               (width - 0.10, 0.055, upper_h), "window")

    # Outer frame, sill and lintel.
    for uu in (-width * 0.5, width * 0.5):
        facade_box(arch, origin, tangent, outward, u + uu, 0.12,
                   floor_z + lower_h + upper_h * 0.5 + 0.08,
                   (0.13, 0.16, upper_h + 0.30), frame, 0.006)
    for zz in (lower_h + 0.08, lower_h + upper_h + 0.20):
        facade_box(arch, origin, tangent, outward, u, 0.12, floor_z + zz,
                   (width + 0.16, 0.18, 0.13), frame, 0.006)
    facade_box(arch, origin, tangent, outward, u, 0.17, floor_z + lower_h + 0.12,
               (width + 0.28, 0.28, 0.10), "wood", 0.008)

    # Fine lattice: vertical bars, regular horizontals, and central diamonds.
    lattice_bottom = floor_z + upper_bottom + 0.08
    for j in range(1, 7):
        uu = -width * 0.5 + width * j / 7
        facade_box(arch, origin, tangent, outward, u + uu, 0.18,
                   lattice_bottom + upper_h * 0.5,
                   (0.045, 0.075, upper_h - 0.08), "wood_dark")
    for j in range(1, 6):
        zz = lattice_bottom + upper_h * j / 6
        facade_box(arch, origin, tangent, outward, u, 0.185, zz,
                   (width - 0.10, 0.075, 0.045), "wood_dark")
    # Crossed corner accents make the windows read as traditional lattice.
    if width > 1.25 and upper_h > 1.3:
        for sign in (-1, 1):
            uc = u + sign * width * 0.235
            zc = lattice_bottom + upper_h * 0.52
            w = width * 0.19
            h = upper_h * 0.24
            p1 = origin + tangent * (uc - w) + outward * 0.225 + Vector((0, 0, zc - h))
            p2 = origin + tangent * (uc + w) + outward * 0.225 + Vector((0, 0, zc + h))
            p3 = origin + tangent * (uc + w) + outward * 0.225 + Vector((0, 0, zc - h))
            p4 = origin + tangent * (uc - w) + outward * 0.225 + Vector((0, 0, zc + h))
            arch.beam("wood", p1, p2, 0.032, 0.038)
            arch.beam("wood", p3, p4, 0.032, 0.038)


def build_storey(arch, width, depth, floor_z, column_h, bay_count,
                 detailed=True, central_door=False):
    x_columns = [
        -width * 0.5 + width * i / bay_count for i in range(bay_count + 1)
    ]
    y_columns = [-depth * 0.5, 0, depth * 0.5]

    # Columns on the long facades.
    for y in (-depth * 0.5, depth * 0.5):
        for x in x_columns:
            build_column(arch, x, y, floor_z, column_h,
                         0.22 if width > 10 else 0.17)
    # Side columns excluding corners already built.
    for x in (-width * 0.5, width * 0.5):
        for y in y_columns[1:-1]:
            build_column(arch, x, y, floor_z, column_h,
                         0.22 if width > 10 else 0.17)
        if bay_count <= 4:
            for y in (-depth * 0.25, depth * 0.25):
                build_column(arch, x, y, floor_z, column_h, 0.16)

    beam_z = floor_z + column_h - 0.12
    for y in (-depth * 0.5, depth * 0.5):
        arch.box("red_dark", (0, y, beam_z), (width + 0.55, 0.34, 0.38), 0.018)
        arch.box("teal", (0, y + (-0.19 if y < 0 else 0.19), beam_z - 0.03),
                 (width + 0.35, 0.055, 0.16), 0.005)
        arch.box("gold", (0, y + (-0.225 if y < 0 else 0.225), beam_z + 0.13),
                 (width + 0.25, 0.035, 0.035))
    for x in (-width * 0.5, width * 0.5):
        arch.box("red_dark", (x, 0, beam_z), (0.34, depth + 0.45, 0.38), 0.018)
        arch.box("teal", (x + (-0.19 if x < 0 else 0.19), 0, beam_z - 0.03),
                 (0.055, depth + 0.30, 0.16), 0.005)

    # A second lower tie beam adds depth to the column grid.
    for y in (-depth * 0.5, depth * 0.5):
        arch.box("red", (0, y, floor_z + column_h * 0.79),
                 (width + 0.20, 0.20, 0.20), 0.01)

    wall_depth = depth * 0.5 - 0.28
    wall_width = width * 0.5 - 0.22
    for side in ("front", "back", "right", "left"):
        tangent, outward, _ = facade_basis(side)
        if side in ("front", "back"):
            origin = Vector((0, -wall_depth if side == "front" else wall_depth, 0))
            positions = x_columns
        else:
            origin = Vector((-wall_width if side == "left" else wall_width, 0, 0))
            positions = [-depth * 0.5 + depth * i / 2 for i in range(3)]

        for i in range(len(positions) - 1):
            a, b = positions[i], positions[i + 1]
            u = (a + b) * 0.5
            bay_width = abs(b - a) - 0.28
            # The main six-bay facade has a generous pair of central door bays.
            is_door = (central_door and side == "front"
                       and i in (len(positions) // 2 - 1, len(positions) // 2))
            add_window(arch, origin, tangent, outward, u, floor_z + 0.06,
                       bay_width, column_h - 0.48, is_door)


def build_column(arch, x, y, floor_z, height, radius):
    arch.cyl("stone_trim", (x, y, floor_z), (x, y, floor_z + 0.20),
             radius * 1.55, radius * 1.35, 12)
    arch.cyl("red", (x, y, floor_z + 0.18), (x, y, floor_z + height - 0.18),
             radius, radius * 0.94, 16)
    for z in (floor_z + 0.27, floor_z + height - 0.28):
        arch.cyl("gold", (x, y, z), (x, y, z + 0.075),
                 radius * 1.08, radius * 1.08, 16)
    arch.box("red_dark", (x, y, floor_z + height - 0.10),
             (radius * 2.7, radius * 2.7, 0.20), 0.015)


def build_deck_and_railing(arch, width, depth, z, main=False):
    arch.box("wood_dark", (0, 0, z - 0.16), (width + 1.45, depth + 1.35, 0.26), 0.025)
    arch.box("wood", (0, 0, z - 0.025), (width + 1.58, depth + 1.48, 0.08), 0.01)
    arch.box("gold", (0, -depth * 0.5 - 0.75, z - 0.13),
             (width + 1.45, 0.035, 0.055))
    rail_w = width + 1.22
    rail_d = depth + 1.12
    # Continuous warm timber gallery railings.
    railing(arch, (-rail_w * 0.5, -rail_d * 0.5), (rail_w * 0.5, -rail_d * 0.5),
            z + 0.02, "wood", 1.35 if main else 1.2)
    railing(arch, (-rail_w * 0.5, rail_d * 0.5), (rail_w * 0.5, rail_d * 0.5),
            z + 0.02, "wood", 1.35 if main else 1.2)
    railing(arch, (-rail_w * 0.5, -rail_d * 0.5), (-rail_w * 0.5, rail_d * 0.5),
            z + 0.02, "wood", 1.35 if main else 1.2)
    railing(arch, (rail_w * 0.5, -rail_d * 0.5), (rail_w * 0.5, rail_d * 0.5),
            z + 0.02, "wood", 1.35 if main else 1.2)


# ---------------------------------------------------------------------------
# Dougong bracket sets
# ---------------------------------------------------------------------------


def dougong(arch, x, y, z, side, scale=1.0):
    tangent, outward, _ = facade_basis(side)
    origin = Vector((x, y, z))

    def b(u, v, dz, su, sv, sz, key):
        facade_box(arch, origin, tangent, outward, u, v, dz,
                   (su * scale, sv * scale, sz * scale), key, 0.006 * scale)

    b(0, 0, 0.08, 0.34, 0.34, 0.16, "red_dark")
    b(0, 0, 0.22, 0.95, 0.24, 0.13, "teal")
    for u in (-0.36, 0.36):
        b(u, 0, 0.32, 0.16, 0.22, 0.13, "gold")
    b(0, 0, 0.35, 0.24, 0.82, 0.13, "red")
    for v in (-0.31, 0.31):
        b(0, v, 0.45, 0.20, 0.17, 0.12, "gold")
    b(0, 0, 0.48, 1.28, 0.22, 0.12, "red_dark")
    b(0, 0, 0.59, 0.22, 1.08, 0.12, "teal")
    b(0, 0, 0.68, 1.52, 0.28, 0.10, "teal")
    for u in (-0.58, 0.58):
        b(u, 0, 0.60, 0.15, 0.20, 0.16, "red")
    for v in (-0.48, 0.48):
        b(0, v, 0.69, 0.18, 0.18, 0.14, "red")


def brackets_for_storey(arch, width, depth, eave_z, roof_a, roof_b, scale=1.0):
    # Bracket sets sit over columns and at intermediate positions.
    z = eave_z - 0.69 * scale
    xs = [-width * 0.5 + width * i / 6 for i in range(7)]
    ys = [-depth * 0.5 + depth * i / 4 for i in range(5)]
    for side in ("front", "back"):
        y = -depth * 0.5 if side == "front" else depth * 0.5
        for x in xs:
            dougong(arch, x, y, z, side, scale)
    for side in ("left", "right"):
        x = -width * 0.5 if side == "left" else width * 0.5
        for y in ys[1:-1]:
            dougong(arch, x, y, z, side, scale)


# ---------------------------------------------------------------------------
# Curved hip roofs, tile ribs, rafters, ridges and corner ornaments
# ---------------------------------------------------------------------------


class RoofShape:
    def __init__(self, a, b, eave, height, lift):
        self.a = a
        self.b = b
        self.eave = eave
        self.height = height
        self.lift = lift
        self.r = max(0.30, a - b)

    def point(self, face, u, t, offset=0.0):
        # t=0 is the main ridge; t=1 is the eave. u runs across each slope.
        half_x = self.r + (self.a - self.r) * t
        z = (self.eave + self.height * (1.0 - t) ** 1.72
             + self.lift * abs(u) ** 5 * t ** 3.4 + offset)
        if face == "front":
            return Vector((u * half_x, -self.b * t, z))
        if face == "back":
            return Vector((u * half_x, self.b * t, z))
        half_y = self.b * t
        x = math.copysign(self.r + (self.a - self.r) * t, 1 if face == "right" else -1)
        return Vector((x, u * half_y, z))

    def perimeter_point(self, corner, t=1.0, extra=0.0):
        sx = 1 if corner[0] > 0 else -1
        sy = 1 if corner[1] > 0 else -1
        # HIP corresponds to front/back u=sx and side u=sy.
        p = Vector((sx * (self.r + (self.a - self.r) * t),
                    sy * self.b * t,
                    self.eave + self.lift * t ** 3.4 + self.height * (1 - t) ** 1.72))
        if extra:
            p += Vector((sx * extra, sy * extra * 0.72, extra * 0.55))
        return p


def create_roof(arch, name, a, b, eave, height, lift, tile_spacing=0.40):
    shape = RoofShape(a, b, eave, height, lift)
    nu = 36
    nt = 20
    roof = MeshBatch(name + "-surface")
    for face in ("front", "back", "left", "right"):
        grid = []
        for j in range(nt + 1):
            t = j / nt
            row = []
            for i in range(nu + 1):
                u = -1 + 2 * i / nu
                row.append(roof.vertex(shape.point(face, u, t)))
            grid.append(row)
        for j in range(nt):
            for i in range(nu):
                # Winding is corrected below by recalculating normals with bmesh.
                roof.face((grid[j][i], grid[j][i + 1],
                           grid[j + 1][i + 1], grid[j + 1][i]), True)

    obj = roof.finish(arch.collection, arch.materials["roof"])
    # Weld the four slopes at hips/ridge, recalculate outward normals, and give
    # the roof a real visible thickness at its eaves.
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.0001)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    solid = obj.modifiers.new("roof board thickness", 'SOLIDIFY')
    solid.thickness = 0.13
    solid.offset = -1.0
    solid.use_even_offset = True
    bevel = obj.modifiers.new("soft tile edge", 'BEVEL')
    bevel.width = 0.025
    bevel.segments = 2
    bevel.limit_method = 'ANGLE'

    # Tile ribs follow the slope and fan gently towards the eaves.
    for face in ("front", "back", "left", "right"):
        span = 2 * a if face in ("front", "back") else 2 * b
        count = max(10, int(span / tile_spacing))
        for i in range(count + 1):
            u = -0.985 + 1.97 * i / count
            points = [shape.point(face, u, 0.025 + 0.975 * j / 15, 0.055)
                      for j in range(16)]
            arch.tube("tile", points, 0.036 if a > 6 else 0.031, 6)

            # Round tile ends project just beyond the eave.
            if i % 1 == 0:
                p = shape.point(face, u, 1.0, 0.015)
                if face in ("front", "back"):
                    direction = Vector((0, -1 if face == "front" else 1, -0.10))
                else:
                    direction = Vector((-1 if face == "left" else 1, 0, -0.10))
                arch.cyl("ridge", p - direction * 0.055, p + direction * 0.075,
                         0.071 if a > 6 else 0.060, 0.066, 10)

        # Horizontal courses are finer and darker than the prominent ribs.
        for t in (0.20, 0.34, 0.48, 0.61, 0.73, 0.84, 0.93):
            points = [shape.point(face, -0.995 + 1.99 * i / 28, t, 0.027)
                      for i in range(29)]
            arch.tube("roof", points, 0.012, 4)

        # Exposed rafter tails below the eave.
        rafter_count = max(10, int(span / 0.64))
        for i in range(rafter_count + 1):
            u = -0.96 + 1.92 * i / rafter_count
            p1 = shape.point(face, u, 0.69, -0.18)
            p2 = shape.point(face, u, 0.985, -0.18)
            arch.beam("wood_dark", p1, p2, 0.085, 0.12)

        # Curved fascia and a narrow painted line below it.
        edge = [shape.point(face, -1 + 2 * i / 36, 1.0, -0.035)
                for i in range(37)]
        arch.tube("wood_dark", edge, 0.115, 8)
        painted = [p + Vector((0, 0, -0.18)) for p in edge]
        arch.tube("teal", painted, 0.055, 6)
        gold_line = [p + Vector((0, 0, -0.105)) for p in edge]
        arch.tube("gold", gold_line, 0.018, 5)

    # Four hip ridges, upturned corner horns, and small guardian figures.
    for sx, sy in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        points = []
        for j in range(18):
            t = 0.02 + 0.98 * j / 17
            points.append(shape.perimeter_point((sx, sy), t, 0.075))
        arch.tube("ridge", points, 0.115 if a > 6 else 0.09, 8)

        corner = shape.perimeter_point((sx, sy), 1.0, 0.10)
        outward = Vector((sx, sy * 0.72, 0))
        horn = [
            corner,
            corner + outward * 0.24 + Vector((0, 0, 0.08)),
            corner + outward * 0.44 + Vector((0, 0, 0.30)),
            corner + outward * 0.48 + Vector((0, 0, 0.62)),
            corner + outward * 0.36 + Vector((0, 0, 0.82)),
        ]
        arch.tube("ridge", horn, 0.105, 8,
                  radii=[0.13, 0.12, 0.10, 0.065, 0.025])
        arch.sphere("gold", horn[-1], (0.055, 0.055, 0.07), 8, 4)

        for k, t in enumerate((0.57, 0.68, 0.78, 0.87)):
            p = shape.perimeter_point((sx, sy), t, 0.19)
            arch.box("gold" if k == 3 else "ridge", p,
                     (0.16, 0.20, 0.18), 0.012)
            arch.sphere("ridge", p + Vector((0, 0, 0.15)),
                        (0.085, 0.075, 0.105), 8, 5)

    # Main horizontal ridge and paired chiwen-like end ornaments.
    z_top = eave + height + 0.10
    arch.cyl("ridge", (-shape.r - 0.20, 0, z_top),
             (shape.r + 0.20, 0, z_top), 0.145, 0.145, 12)
    arch.box("ridge", (0, 0, z_top - 0.10),
             (2 * shape.r + 0.45, 0.30, 0.16), 0.025)
    for sx in (-1, 1):
        x = sx * (shape.r + 0.10)
        p0 = Vector((x, 0, z_top))
        points = [
            p0,
            p0 + Vector((sx * 0.24, 0, 0.16)),
            p0 + Vector((sx * 0.35, 0, 0.43)),
            p0 + Vector((sx * 0.24, 0, 0.68)),
            p0 + Vector((-sx * 0.02, 0, 0.78)),
        ]
        arch.tube("ridge", points, 0.13, 8,
                  radii=[0.17, 0.16, 0.13, 0.08, 0.035])
        arch.sphere("gold", points[-1], (0.055, 0.055, 0.055), 8, 4)

    # Central ridge jewel, small and architectural rather than textual.
    arch.cyl("gold", (0, 0, z_top + 0.08), (0, 0, z_top + 0.32),
             0.10, 0.14, 10)
    arch.sphere("gold", (0, 0, z_top + 0.40), (0.15, 0.15, 0.19), 10, 6)

    return shape


# ---------------------------------------------------------------------------
# Scene assembly
# ---------------------------------------------------------------------------


def clear_scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for datablocks in (
        bpy.data.meshes, bpy.data.curves, bpy.data.materials,
        bpy.data.cameras, bpy.data.lights,
    ):
        for block in list(datablocks):
            if block.users == 0:
                datablocks.remove(block)


def point_at(obj, target):
    direction = Vector(target) - obj.location
    obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()


def add_area_light(name, location, target, energy, size, color):
    data = bpy.data.lights.new(name, 'AREA')
    data.energy = energy
    data.shape = 'DISK'
    data.size = size
    data.color = color
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    point_at(obj, target)
    return obj


def build_temple():
    scene = bpy.context.scene
    clear_scene()

    architecture_collection = bpy.data.collections.new("Temple Architecture")
    scene.collection.children.link(architecture_collection)
    lighting_collection = bpy.data.collections.new("Studio Lighting")
    scene.collection.children.link(lighting_collection)
    camera_collection = bpy.data.collections.new("Cameras")
    scene.collection.children.link(camera_collection)

    arch = Architecture(architecture_collection)
    create_materials(arch)

    build_platform(arch)

    # Ground is deliberately plain, dark and non-image-based.
    arch.box("ground", (0, 0, -0.16), (2000, 2000, 0.20))

    floor1 = 1.27
    build_storey(arch, 12.0, 7.4, floor1, 3.95, 6, True, True)
    build_deck_and_railing(arch, 12.0, 7.4, 6.18, True)
    brackets_for_storey(arch, 12.0, 7.4, 5.63, 8.25, 6.05, 1.0)
    create_roof(arch, "Lower Curved Hip Roof", 8.25, 6.05, 5.63, 1.55, 0.48, 0.40)

    # The second gallery and hall emerge through the lower roof.
    floor2 = 6.20
    build_storey(arch, 9.25, 5.45, floor2, 3.32, 5, True, False)
    build_deck_and_railing(arch, 9.25, 5.45, 10.12, False)
    brackets_for_storey(arch, 9.25, 5.45, 9.55, 6.85, 4.95, 0.82)
    create_roof(arch, "Middle Curved Hip Roof", 6.85, 4.95, 9.55, 1.72, 0.40, 0.38)

    floor3 = 10.14
    build_storey(arch, 6.55, 3.80, floor3, 3.14, 4, True, False)
    # The wider second-storey deck already forms the gallery around this floor.
    brackets_for_storey(arch, 6.55, 3.80, 13.58, 5.45, 3.95, 0.68)
    top_roof = create_roof(arch, "Upper Curved Hip Roof", 5.45, 3.95,
                           13.58, 2.28, 0.42, 0.34)

    # The top ridge gets a slender terminal finial for a clear silhouette.
    z_top = 13.58 + 2.28
    arch.cyl("gold", (0, 0, z_top + 0.35), (0, 0, z_top + 0.82),
             0.075, 0.035, 10)
    arch.sphere("gold", (0, 0, z_top + 0.60), (0.12, 0.12, 0.16), 10, 6)

    objects = arch.finish()
    # Roof shells are separate objects so Solidify can give each curved surface
    # a visible thickness; include them in scene statistics.
    objects.extend(
        obj for obj in architecture_collection.objects if obj.type == 'MESH'
        and obj not in objects
    )

    # Lighting: warm key, cool rim and broad fill for readable dark materials.
    add_area_light("Warm Key", (-11, -15, 23), (0, 0, 7),
                   2600, 11, (1.0, 0.79, 0.60))
    add_area_light("Cool Rim", (10, 11, 20), (0, 0, 8),
                   3400, 9, (0.54, 0.70, 1.0))
    add_area_light("Soft Fill", (15, -8, 12), (0, 0, 7),
                   1450, 10, (0.64, 0.77, 1.0))
    add_area_light("Front Base Softbox", (-2, -16, 6), (0, -2, 3),
                   650, 8, (1.0, 0.66, 0.42))

    world = bpy.data.worlds.new("Dark Blue Studio World")
    scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.009, 0.014, 0.026, 1)
    background.inputs["Strength"].default_value = 0.28

    # Render defaults.
    scene.render.engine = 'BLENDER_EEVEE'
    if hasattr(scene, "eevee"):
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = 64
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = True
        if hasattr(scene.eevee, "use_shadows"):
            scene.eevee.use_shadows = True
    scene.render.resolution_x = 1600
    scene.render.resolution_y = 1100
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.render.film_transparent = False

    try:
        scene.view_settings.view_transform = 'AgX'
    except Exception:
        pass
    try:
        scene.view_settings.look = 'AgX - Medium High Contrast'
    except Exception:
        pass
    scene.view_settings.exposure = 0.45

    cameras = {}
    shot_specs = {
        "hero": {
            "location": (31.5, -40.5, 25.5),
            "target": (0.0, -0.2, 8.65),
            "lens": 44.0,
            "size": (1600, 1100),
        },
        "detail-roof": {
            "location": (10.8, -12.2, 8.1),
            "target": (3.15, -2.55, 9.45),
            "lens": 58.0,
            "size": (1400, 1000),
        },
        "detail-base": {
            "location": (10.8, -18.8, 6.0),
            "target": (0.2, -4.7, 2.45),
            "lens": 45.0,
            "size": (1400, 1000),
        },
    }
    for name, spec in shot_specs.items():
        data = bpy.data.cameras.new(name + "-camera")
        data.lens = spec["lens"]
        data.sensor_width = 36
        data.clip_start = 0.08
        data.clip_end = 1200
        data.dof.use_dof = False
        obj = bpy.data.objects.new(name, data)
        camera_collection.objects.link(obj)
        obj.location = spec["location"]
        point_at(obj, spec["target"])
        obj["target"] = spec["target"]
        obj["shot_width"] = spec["size"][0]
        obj["shot_height"] = spec["size"][1]
        cameras[name] = obj

    scene.camera = cameras["hero"]
    scene["asset_description"] = "Procedural three-tier Chinese pavilion; no external textures"
    scene["units"] = "metres, artistic scale"
    return objects, cameras, shot_specs


def mesh_statistics(objects):
    base_vertices = 0
    base_triangles = 0
    base_polygons = 0
    for obj in objects:
        if obj.type != 'MESH':
            continue
        mesh = obj.data
        base_vertices += len(mesh.vertices)
        base_polygons += len(mesh.polygons)
        base_triangles += sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)

    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_triangles = 0
    eval_vertices = 0
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        try:
            mesh = evaluated.to_mesh()
        except Exception:
            continue
        eval_vertices += len(mesh.vertices)
        eval_triangles += sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)
        evaluated.to_mesh_clear()
    return {
        "mesh_objects": len([o for o in objects if o.type == 'MESH']),
        "base_vertices": base_vertices,
        "base_polygons": base_polygons,
        "base_triangles": base_triangles,
        "evaluated_vertices_with_modifiers": eval_vertices,
        "evaluated_triangles_with_modifiers": eval_triangles,
        "note": "Render-mesh statistics only; no watertightness or printability claim.",
    }


def render_shot(name, camera, spec, preview=False):
    scene = bpy.context.scene
    scene.camera = camera
    scene.render.resolution_x = spec["size"][0]
    scene.render.resolution_y = spec["size"][1]
    scene.render.resolution_percentage = 50 if preview else 100
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 16 if preview else 64
    suffix = "-preview" if preview else ""
    filename = f"temple-{name}{suffix}.png"
    scene.render.filepath = str(OUT_DIR / filename)
    print(f"RENDER_START {name} {scene.render.resolution_x * scene.render.resolution_percentage // 100}"
          f"x{scene.render.resolution_y * scene.render.resolution_percentage // 100}", flush=True)
    bpy.ops.render.render(write_still=True)
    print(f"RENDER_DONE {scene.render.filepath}", flush=True)


def main():
    bpy.context.preferences.filepaths.save_version = 0
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    preview = "--preview" in argv
    no_render = "--no-render" in argv
    selected = None
    for arg in argv:
        if arg.startswith("--shots="):
            selected = [x.strip() for x in arg.split("=", 1)[1].split(",") if x.strip()]

    objects, cameras, specs = build_temple()
    stats = mesh_statistics(objects)
    print("MESH_STATS " + json.dumps(stats, ensure_ascii=False), flush=True)

    bpy.context.scene.render.resolution_x = 1600
    bpy.context.scene.render.resolution_y = 1100
    bpy.context.scene.render.resolution_percentage = 100
    bpy.context.scene.render.filepath = str(OUT_DIR / "temple-hero.png")
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_DIR / "temple.blend"))
    print(f"BLEND_SAVED {OUT_DIR / 'temple.blend'}", flush=True)

    if not no_render:
        for name in ("hero", "detail-roof", "detail-base"):
            if selected and name not in selected:
                continue
            render_shot(name, cameras[name], specs[name], preview)

    # Leave the saved file in its final-quality hero configuration.
    scene = bpy.context.scene
    scene.camera = cameras["hero"]
    scene.render.resolution_x = 1600
    scene.render.resolution_y = 1100
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(OUT_DIR / "temple-hero.png")
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 64
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT_DIR / "temple.blend"))
    print("BUILD_COMPLETE", flush=True)


if __name__ == "__main__":
    main()
