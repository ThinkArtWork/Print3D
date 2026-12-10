"""Child process: report cylindrical holes and parallel planar gaps from STEP.

Run as ``python -I -B feature_worker.py model.step features.json``.  OCCT is
imported only here, so the core Print3D install has no CAD dependency.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

MAX_PLANES = 400
MAX_GAPS = 20
MAX_GAP_MM = 25.0


# _write/_round/_bbox are intentionally duplicated with the other worker.
# Workers run under ``python -I -B`` and cannot import the print3d package;
# keeping the helpers self-contained is what makes that isolation possible.


def _write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _round(value: float, digits: int = 3) -> float:
    return round(float(value), digits) + 0.0


def _bbox(shape: Any) -> tuple[float, float, float, float, float, float]:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, True)
    low = box.CornerMin()
    high = box.CornerMax()
    return (low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z())


def _overlaps(
    box_a: tuple[float, ...], box_b: tuple[float, ...], axis: int, margin: float = 0.5
) -> bool:
    """Whether two face boxes overlap on the two axes perpendicular to *axis*."""

    others = [index for index in range(3) if index != axis]
    return all(
        min(box_a[index + 3], box_b[index + 3]) - max(box_a[index], box_b[index]) > margin
        for index in others
    )


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: feature_worker.py model.step features.json", file=sys.stderr)
        return 2
    step_path = Path(sys.argv[1])
    result_path = Path(sys.argv[2])
    try:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.BRepGProp import BRepGProp
        from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
        from OCP.gp import gp_Pnt
        from OCP.GProp import GProp_GProps
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS
    except ImportError as exc:  # pragma: no cover - depends on the CAD extra
        _write(
            result_path,
            {
                "ok": False,
                "code": "cad_extra_missing",
                "error": f"OCCT is not importable in this interpreter: {exc}",
                "hint": (
                    'Install the CAD extra: uv pip install "print3d[cad]" (or pip), '
                    "or set config.cad.python, then run `print3d doctor`."
                ),
            },
        )
        return 0

    reader = STEPControl_Reader()
    if reader.ReadFile(str(step_path)) != IFSelect_RetDone:
        _write(result_path, {"ok": False, "error": "OCCT could not read the STEP file"})
        return 0
    reader.TransferRoots()
    shape = reader.OneShape()
    overall = _bbox(shape)

    solid = None
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    if explorer.More():
        solid = TopoDS.Solid(explorer.Current())
    classifier = BRepClass3d_SolidClassifier(solid) if solid is not None else None

    def inside(point: Any) -> bool:
        if classifier is None:
            return False
        classifier.Perform(point, 1e-6)
        return classifier.State() == TopAbs_IN

    faces: list[tuple] = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        faces.append(TopoDS.Face(explorer.Current()))
        explorer.Next()

    holes: list[dict] = []
    seen_holes: set[tuple] = set()
    planes: list[dict] = []
    seen_planes: set[tuple] = set()

    for face in faces:
        surface = BRepAdaptor_Surface(face)
        kind = surface.GetType()
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        area = float(props.Mass())
        if area <= 0:
            continue
        if kind == GeomAbs_Cylinder:
            cylinder = surface.Cylinder()
            radius = float(cylinder.Radius())
            if radius <= 0:
                continue
            axis = cylinder.Axis()
            direction = axis.Direction()
            vector = (float(direction.X()), float(direction.Y()), float(direction.Z()))
            if not any(vector):
                continue
            centre = props.CentreOfMass()
            point = (float(centre.X()), float(centre.Y()), float(centre.Z()))
            depth = area / (2.0 * math.pi * radius)
            # Slivers where a cylinder is interrupted by another feature are
            # not holes; the gear root, for example, exposes many tiny arcs.
            if depth < 0.3:
                continue
            # Classify material just outside the cylinder: a hole has material
            # behind the surface, a boss or rod has air there.
            pick = (1.0, 0.0, 0.0) if abs(vector[0]) < 0.9 else (0.0, 1.0, 0.0)
            radial = (
                vector[1] * pick[2] - vector[2] * pick[1],
                vector[2] * pick[0] - vector[0] * pick[2],
                vector[0] * pick[1] - vector[1] * pick[0],
            )
            norm = math.sqrt(sum(component * component for component in radial))
            if norm <= 1e-9:
                continue
            radial = tuple(component / norm for component in radial)
            probe = gp_Pnt(
                point[0] + radial[0] * (radius + 0.05),
                point[1] + radial[1] * (radius + 0.05),
                point[2] + radial[2] * (radius + 0.05),
            )
            if not inside(probe):
                continue
            # Deduplicate split faces of the same cylinder by its axis line.
            projection = point[0] * vector[0] + point[1] * vector[1] + point[2] * vector[2]
            perpendicular = tuple(point[index] - projection * vector[index] for index in range(3))
            key = (
                round(radius, 2),
                tuple(round(component, 2) for component in vector),
                tuple(round(component, 1) for component in perpendicular),
            )
            if key in seen_holes:
                continue
            seen_holes.add(key)
            dominant = max(range(3), key=lambda index: abs(vector[index]))
            span = overall[dominant + 3] - overall[dominant]
            through = span > 0 and depth >= 0.95 * span
            holes.append(
                {
                    "diameter_mm": _round(radius * 2.0),
                    "radius_mm": _round(radius),
                    "depth_mm": _round(depth),
                    "through_estimate": bool(through),
                    "axis": [_round(component, 3) for component in vector],
                    "origin_mm": [_round(component) for component in point],
                    # The face centroid is on the cylinder axis at mid-depth.
                    # XY is the hole centre for vertical holes; centre_mm keeps
                    # the axial position so horizontal holes stay interpretable.
                    "position_mm": [_round(point[0]), _round(point[1])],
                    "center_mm": [
                        _round(point[0]),
                        _round(point[1]),
                        _round(point[2]),
                    ],
                    "method": "step_cylinders",
                }
            )
        elif kind == GeomAbs_Plane:
            plane = surface.Plane()
            normal = plane.Axis().Direction()
            vector = (float(normal.X()), float(normal.Y()), float(normal.Z()))
            centre = props.CentreOfMass()
            centroid = (float(centre.X()), float(centre.Y()), float(centre.Z()))
            offset = sum(centroid[index] * vector[index] for index in range(3))
            key = (
                tuple(round(component, 2) for component in vector),
                round(offset, 2),
            )
            if key in seen_planes:
                continue
            seen_planes.add(key)
            planes.append(
                {
                    "area_mm2": _round(area, 2),
                    "normal": [_round(component) for component in vector],
                    "centroid_mm": [_round(component) for component in centroid],
                    "_offset": offset,
                    "_box": _bbox(face),
                }
            )

    gaps: list[dict] = []
    seen_gaps: set[tuple] = set()
    planes.sort(key=lambda item: item["area_mm2"], reverse=True)
    limited = planes[:MAX_PLANES]
    for first in range(len(limited)):
        for second in range(first + 1, len(limited)):
            one, two = limited[first], limited[second]
            normal_one = one["normal"]
            normal_two = two["normal"]
            dot = sum(normal_one[index] * normal_two[index] for index in range(3))
            if abs(dot) < 0.999:
                continue
            gap = abs(one["_offset"] - two["_offset"])
            if gap <= 0.1 or gap > MAX_GAP_MM:
                continue
            axis = max(range(3), key=lambda index: abs(normal_one[index]))
            if not _overlaps(one["_box"], two["_box"], axis):
                continue
            key = (round(gap, 2), round(float(normal_one[axis]), 1))
            if key in seen_gaps:
                continue
            seen_gaps.add(key)
            gaps.append(
                {
                    "gap_mm": _round(gap),
                    "axis": "xyz"[axis],
                    "normal": normal_one,
                    "area_mm2": _round(min(one["area_mm2"], two["area_mm2"]), 2),
                }
            )
    gaps.sort(key=lambda item: item["gap_mm"])
    gaps = gaps[:MAX_GAPS]
    holes.sort(key=lambda item: item["diameter_mm"])

    for plane in planes:
        plane.pop("_offset", None)
        plane.pop("_box", None)

    _write(
        result_path,
        {
            "ok": True,
            "holes": holes,
            "planes": planes,
            "gaps": gaps,
            "min_parallel_gap_mm": gaps[0]["gap_mm"] if gaps else None,
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
