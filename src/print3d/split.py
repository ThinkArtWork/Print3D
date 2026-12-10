"""Planar split of a parametric part into printable assembly pieces.

The heavy work happens inside the same sandboxed build123d interpreter that
runs ``model.py``: the stored ``model.step`` is imported through ``INPUT_STEP``,
cut by planes that are pulled back by ``gap_mm / 2`` on each side, and drilled
with dowel holes that sit on the *original* plane so both pieces stay coaxial
after the gap is applied.

The cut semantics are physical, not boolean-quadrant:

* a cut only splits the pieces that actually straddle its plane, so two parallel
  planes make three pieces;
* pieces are ordered negative-side-first per cut, which makes the numbering
  stable and readable;
* a cut that misses a piece leaves that piece whole and drills nothing on it.

Only parametric (build123d) revisions are split here.  A mesh has no stored cut
history, and splitting it in Blender needs a separate reviewed path; the tool
refuses rather than guessing.
"""

from __future__ import annotations

import json
import math
from typing import Any

from .errors import InvalidArgument

MAX_CUTS = 3
MIN_GAP_MM = 0.0
MAX_GAP_MM = 2.0
MAX_POINT_MM = 5000.0
DOWEL = {"diameter": 4.0, "depth": 6.0, "clearance": 0.2}
DOWEL_LIMITS = {
    "diameter": (1.0, 20.0),
    "depth": (1.0, 60.0),
    "clearance": (0.0, 1.0),
}


def _number(value: Any, name: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidArgument(f"{name} must be a number", hint="Use millimetres, e.g. 4.0.")
    value = float(value)
    if not math.isfinite(value) or value < minimum or value > maximum:
        raise InvalidArgument(
            f"{name} must be between {minimum:g} and {maximum:g} mm",
            hint="Values are millimetres.",
        )
    return value


def _vector(value: Any, name: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise InvalidArgument(f"{name} must be a [x, y, z] list of numbers")
    result = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise InvalidArgument(f"{name}[{index}] must be a number")
        item = float(item)
        if not math.isfinite(item) or abs(item) > MAX_POINT_MM:
            raise InvalidArgument(f"{name}[{index}] must be a finite millimetre value")
        result.append(item)
    return result


def normalise_cuts(
    cuts: list[dict[str, Any]] | None,
    *,
    gap_mm: float,
    connector: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Validate the cut list and normalise the optional dowel connector."""

    if not isinstance(cuts, list) or not cuts:
        raise InvalidArgument(
            "cuts must be a non-empty list of {point, normal} planes",
            hint=(
                'Example: cuts=[{"point": [0, 0, 20], "normal": [0, 0, 1]}] cuts the '
                "part 20 mm up and gives two pieces."
            ),
        )
    if len(cuts) > MAX_CUTS:
        raise InvalidArgument(f"at most {MAX_CUTS} cuts are supported per split")
    gap = _number(gap_mm, "gap_mm", minimum=MIN_GAP_MM, maximum=MAX_GAP_MM)

    pin: dict[str, float] | None = None
    if connector:
        if not isinstance(connector, dict):
            raise InvalidArgument("connector must be an object")
        kind = connector.get("type", "dowel")
        if kind != "dowel":
            raise InvalidArgument(
                f"connector type {kind!r} is not supported",
                hint="Only 'dowel' pins are generated: connector={type: 'dowel', diameter, depth, clearance}.",
            )
        pin = {}
        for key, (minimum, maximum) in DOWEL_LIMITS.items():
            value = connector.get(key, DOWEL[key])
            pin[key] = _number(value, f"connector.{key}", minimum=minimum, maximum=maximum)

    normalised: list[dict[str, Any]] = []
    for index, cut in enumerate(cuts):
        if not isinstance(cut, dict):
            raise InvalidArgument(f"cuts[{index}] must be an object")
        point = _vector(cut.get("point"), f"cuts[{index}].point")
        normal = _vector(cut.get("normal"), f"cuts[{index}].normal")
        length = math.sqrt(sum(component * component for component in normal))
        if length <= 1e-9:
            raise InvalidArgument(f"cuts[{index}].normal must not be zero")
        cut_connector = cut.get("connector")
        cut_pin = pin
        if cut_connector:
            if not isinstance(cut_connector, dict):
                raise InvalidArgument(f"cuts[{index}].connector must be an object")
            cut_pin = {key: pin[key] for key in pin} if pin else {}
            for key, (minimum, maximum) in DOWEL_LIMITS.items():
                value = cut_connector.get(key, DOWEL[key])
                cut_pin[key] = _number(
                    value, f"cuts[{index}].connector.{key}", minimum=minimum, maximum=maximum
                )
        normalised.append(
            {
                "point": point,
                "normal": [round(component / length, 9) for component in normal],
                "gap_mm": gap,
                "connector": cut_pin,
            }
        )
    return normalised


def _literal(value: Any) -> str:
    return repr(json.loads(json.dumps(value)))


def part_script(cuts: list[dict[str, Any]], part_index: int) -> str:
    """The stored and executed script for one piece of the split."""

    return f'''"""Print3D split piece {part_index + 1}: cut a stored STEP by planes."""

from build123d import *

CUTS = {_literal(cuts)}
PART_INDEX = {part_index}


def _plane(cut, offset=0.0):
    base = Vector(*cut["point"])
    normal = Vector(*cut["normal"])
    return base, normal, Plane(origin=base + normal * offset, z_dir=normal)


def _side(shape, base, normal):
    return 1 if (shape.center() - base).dot(normal) >= 0.0 else -1


def _straddles(shape, base, normal, tolerance=1e-6):
    box = shape.bounding_box()
    low = box.min
    high = box.max
    distances = [
        ((Vector(x, y, z) - base).dot(normal))
        for x in (low.X, high.X)
        for y in (low.Y, high.Y)
        for z in (low.Z, high.Z)
    ]
    return min(distances) < -tolerance and max(distances) > tolerance


def _key(shape):
    return tuple(
        0 if _side(shape, *_plane(cut)[:2]) < 0 else 1 for cut in CUTS
    )


def _drill(part, cut):
    connector = cut["connector"]
    if not connector:
        return part, 0
    base, normal, _plane_at_zero = _plane(cut)
    side = _side(part, base, normal)
    offset = cut["gap_mm"] / 2.0 * side
    face = None
    for candidate in part.faces().filter_by(GeomType.PLANE):
        centre = candidate.center()
        if abs((centre - base).dot(normal) - offset) > 0.05:
            continue
        if (candidate.normal_at(centre) + normal * side).length > 1e-3:
            continue
        face = candidate
        break
    if face is None:
        return part, 0
    centre = face.center()
    spot = centre - normal * (centre - base).dot(normal)
    radius = connector["diameter"] / 2.0 + connector["clearance"] / 2.0
    depth = connector["depth"] + cut["gap_mm"] / 2.0 + 0.5
    drill = Solid.make_cylinder(radius, depth, plane=Plane(origin=spot, z_dir=normal * (-side)))
    return part.cut(drill), 1


def build_part():
    part = import_step(INPUT_STEP)
    pieces = [part]
    for cut in CUTS:
        base, normal, _ = _plane(cut)
        following = []
        for piece in pieces:
            if not _straddles(piece, base, normal):
                following.append(piece)
                continue
            half_gap = cut["gap_mm"] / 2.0
            low_plane = Plane(origin=base - normal * half_gap, z_dir=normal)
            high_plane = Plane(origin=base + normal * half_gap, z_dir=normal)
            following.append(piece.split(low_plane, keep=Keep.BOTTOM))
            following.append(piece.split(high_plane, keep=Keep.TOP))
        pieces = following
    ordered = sorted(pieces, key=_key)
    print("SPLIT_COUNT=%d" % len(ordered))
    if PART_INDEX >= len(ordered):
        raise ValueError(
            "the cuts produced %d pieces; piece %d does not exist" % (len(ordered), PART_INDEX + 1)
        )
    piece = ordered[PART_INDEX]
    drilled = 0
    for cut in CUTS:
        piece, count = _drill(piece, cut)
        drilled += count
    print("SPLIT_DRILLED=%d" % drilled)
    return piece
'''
