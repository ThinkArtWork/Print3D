"""Child process: measure fit between two STEP solids.

Run as ``python -I -B fit_worker.py a.step b.step fit.json``.  OCCT is
imported only here, so the core Print3D install keeps its light dependency
surface.  The result is geometric evidence, not an assembly kinematics or
tolerance certificate.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

MAX_CYLINDERS = 200
MAX_PAIRS = 40
MAX_GAP_MM = 50.0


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


def _volume(shape: Any) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return abs(float(props.Mass()))


def _cylinders(shape: Any) -> tuple[list[dict], list[dict]]:
    """Return (holes, shafts) as cylinders with a material-side test."""

    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.gp import gp_Pnt
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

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

    faces: list = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        faces.append(TopoDS.Face(explorer.Current()))
        explorer.Next()

    holes: list[dict] = []
    shafts: list[dict] = []
    seen: set[tuple] = set()
    for face in faces:
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Cylinder:
            continue
        cylinder = surface.Cylinder()
        radius = float(cylinder.Radius())
        if radius <= 0:
            continue
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        area = float(props.Mass())
        if area <= 0:
            continue
        depth = area / (2.0 * math.pi * radius)
        if depth < 0.3:
            continue
        axis = cylinder.Axis()
        direction = axis.Direction()
        vector = (float(direction.X()), float(direction.Y()), float(direction.Z()))
        norm = math.sqrt(sum(component * component for component in vector))
        if norm <= 1e-9:
            continue
        vector = tuple(component / norm for component in vector)
        centre = props.CentreOfMass()
        point = (float(centre.X()), float(centre.Y()), float(centre.Z()))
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
        material_outside = inside(probe)
        # The face centroid lies on the cylinder axis at mid-depth.
        projection = sum(point[index] * vector[index] for index in range(3))
        perpendicular = tuple(point[index] - projection * vector[index] for index in range(3))
        key = (
            "hole" if material_outside else "shaft",
            round(radius, 2),
            tuple(round(component, 2) for component in vector),
            tuple(round(component, 1) for component in perpendicular),
        )
        if key in seen:
            continue
        seen.add(key)
        item = {
            "diameter_mm": _round(radius * 2.0),
            "radius_mm": _round(radius),
            "depth_mm": _round(depth),
            "axis": [_round(component, 4) for component in vector],
            "center_mm": [_round(component) for component in point],
            "position_mm": [_round(point[0]), _round(point[1])],
        }
        if material_outside:
            holes.append(item)
        else:
            shafts.append(item)
    holes.sort(key=lambda item: item["diameter_mm"])
    shafts.sort(key=lambda item: item["diameter_mm"])
    return holes[:MAX_CYLINDERS], shafts[:MAX_CYLINDERS]


def _axis_offset(one: dict, two: dict) -> float | None:
    """Perpendicular distance between two parallel cylinder axes."""

    a = one["axis"]
    b = two["axis"]
    dot = sum(a[index] * b[index] for index in range(3))
    if abs(dot) < 0.999:
        return None
    delta = [two["center_mm"][index] - one["center_mm"][index] for index in range(3)]
    along = sum(delta[index] * a[index] for index in range(3))
    radial = [delta[index] - along * a[index] for index in range(3)]
    return math.sqrt(sum(component * component for component in radial))


def _pairs(holes: list[dict], shafts: list[dict]) -> list[dict]:
    pairs: list[dict] = []
    for hole in holes:
        for shaft in shafts:
            offset = _axis_offset(hole, shaft)
            if offset is None or offset > MAX_GAP_MM:
                continue
            clearance = float(hole["diameter_mm"]) - float(shaft["diameter_mm"])
            pairs.append(
                {
                    "hole_diameter_mm": hole["diameter_mm"],
                    "shaft_diameter_mm": shaft["diameter_mm"],
                    "clearance_mm": _round(clearance),
                    "axis_offset_mm": _round(offset),
                    "hole_center_mm": hole["center_mm"],
                    "shaft_center_mm": shaft["center_mm"],
                    "axis": hole["axis"],
                }
            )
    pairs.sort(key=lambda item: (item["axis_offset_mm"], abs(item["clearance_mm"])))
    return pairs[:MAX_PAIRS]


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: fit_worker.py a.step b.step fit.json", file=sys.stderr)
        return 2
    first_path = Path(sys.argv[1])
    second_path = Path(sys.argv[2])
    result_path = Path(sys.argv[3])
    try:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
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

    def read(path: Path) -> Any:
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            return None
        reader.TransferRoots()
        return reader.OneShape()

    first = read(first_path)
    second = read(second_path)
    if first is None or second is None:
        _write(result_path, {"ok": False, "error": "OCCT could not read one of the STEP files"})
        return 0

    distance = None
    distance_error = None
    try:
        extrema = BRepExtrema_DistShapeShape(first, second)
        extrema.Perform()
        if extrema.IsDone():
            candidate = _round(extrema.Value(), 4)
            if math.isfinite(candidate):
                distance = candidate
            else:
                distance_error = "BRepExtrema_DistShapeShape returned a non-finite distance"
        else:
            distance_error = "BRepExtrema_DistShapeShape did not complete"
    except Exception as exc:  # pragma: no cover - defensive for unusual OCCT builds
        distance_error = f"{type(exc).__name__}: {exc}"

    interference = None
    interference_error = None
    try:
        common = BRepAlgoAPI_Common(first, second)
        common.Build()
        if common.IsDone():
            candidate = _round(_volume(common.Shape()), 4)
            if math.isfinite(candidate):
                interference = candidate
            else:
                interference_error = "BRepAlgoAPI_Common returned a non-finite volume"
        else:
            interference_error = "BRepAlgoAPI_Common did not complete"
    except Exception as exc:  # pragma: no cover - defensive for unusual OCCT builds
        interference_error = f"{type(exc).__name__}: {exc}"

    holes, shafts = _cylinders(first)
    _, second_shafts = _cylinders(second)
    pairs = _pairs(holes, second_shafts)
    _write(
        result_path,
        {
            "ok": True,
            # ``ok`` means the worker produced a payload; ``complete`` means both
            # independent measurements succeeded.  The flat values stay for
            # backwards compatibility, but callers must use the explicit success
            # flags rather than an ``or 0.0`` fallback.
            "complete": distance is not None and interference is not None,
            "min_distance_mm": distance,
            "min_distance_ok": distance is not None,
            "min_distance_error": distance_error,
            "interference_volume_mm3": interference,
            "interference_ok": interference is not None,
            "interference_error": interference_error,
            "holes": holes,
            "shafts": second_shafts,
            "pairs": pairs,
            "bbox_a_mm": [_round(value) for value in _bbox(first)],
            "bbox_b_mm": [_round(value) for value in _bbox(second)],
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
