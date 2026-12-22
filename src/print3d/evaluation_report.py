"""Artifact measurement and dimension/feature validation reports."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .evaluation_spec import PROFILE_INFO, TRUSTED_SOURCES
from .preview import load_stl

_EMPTY_COUNTS = {"total": 0, "pass": 0, "fail": 0, "warn": 0, "needs_evidence": 0}
_AXIS_MEASURES = {"bbox_x": 0, "bbox_y": 1, "bbox_z": 2}
_RANGE_MEASURES = {"bbox_max": max, "bbox_min": min}


def _round(value: float | None, digits: int = 3) -> float | None:
    """Round a measurement and normalise -0.0 so JSON round-trips cleanly."""

    return None if value is None else round(float(value), digits) + 0.0


def _axis(values: Any) -> list[float]:
    return [_round(value) for value in values]


def measure_model(path: str | Path) -> dict[str, Any]:
    """Measure the built STL.  This is artifact truth, not script PARAMS truth."""

    triangles = load_stl(path)
    vertices = triangles.reshape(-1, 3)
    low = vertices.min(axis=0)
    high = vertices.max(axis=0)
    volume_cm3: float | None = None
    try:
        signed = float((triangles[:, 0] * np.cross(triangles[:, 1], triangles[:, 2])).sum() / 6.0)
        if abs(signed) > 1e-9:
            volume_cm3 = abs(signed) / 1000.0
    except (TypeError, ValueError):
        volume_cm3 = None
    return {
        "bbox_mm": _axis(high - low),
        "bbox_min_mm": _axis(low),
        "bbox_max_mm": _axis(high),
        "volume_cm3": _round(volume_cm3),
        "triangles": int(len(triangles)),
    }


def _actual_for(measure: str, actual: dict[str, Any]) -> float | None:
    bbox = actual.get("bbox_mm") or []
    if len(bbox) == 3:
        if measure in _AXIS_MEASURES:
            return float(bbox[_AXIS_MEASURES[measure]])
        if measure in _RANGE_MEASURES:
            return float(_RANGE_MEASURES[measure](bbox))
    if measure == "volume_cm3":
        value = actual.get("volume_cm3")
        return float(value) if value is not None else None
    return None


def dimension_report(spec: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any]:
    """Compare named dimensions with artifact measurements.

    Trusted sources (``measured`` and ``user``) block when they miss tolerance.
    ``listing`` and ``assumed`` values are advisory only: a catalogue value can
    be wrong, and an assumption is not evidence.
    """

    rows: list[dict[str, Any]] = []
    for dimension in spec["dimensions"]:
        measured = _actual_for(dimension["measure"], actual)
        nominal = float(dimension["nominal_mm"])
        tolerance = float(dimension["tolerance_mm"])
        source = dimension["source"]
        if measured is None:
            status, error, relative_pct = "needs_evidence", None, None
        else:
            error = measured - nominal
            relative_pct = error / nominal * 100.0 if nominal else None
            if abs(error) <= tolerance + 1e-9:
                status = "pass"
            elif source in TRUSTED_SOURCES:
                status = "fail"
            else:
                status = "warn"
        rows.append(
            {
                "id": dimension["id"],
                "measure": dimension["measure"],
                "nominal_mm": nominal,
                "tolerance_mm": tolerance,
                "actual": _round(measured),
                "error_mm": _round(error),
                "relative_error_pct": _round(relative_pct, 2),
                "source": source,
                "trusted": source in TRUSTED_SOURCES,
                "required": dimension["required"],
                "status": status,
                "blocking": status == "fail" and dimension["required"],
                "note": dimension["note"],
            }
        )

    status, blocking, counts = _summarise_rows(rows, empty_status="pass")
    return {"status": status, "blocking": blocking, "counts": counts, "dimensions": rows}


def _summarise_rows(
    rows: list[dict[str, Any]], *, empty_status: str = "pass"
) -> tuple[str, bool, dict[str, int]]:
    counts = {"total": len(rows)}
    for name in ("pass", "fail", "warn", "needs_evidence"):
        counts[name] = sum(row["status"] == name for row in rows)
    blocking = any(row["blocking"] for row in rows)
    if blocking:
        status = "fail"
    elif any(row["status"] == "needs_evidence" and row["required"] for row in rows):
        status = "needs_evidence"
    elif counts["warn"] or counts["fail"]:
        status = "warn"
    else:
        status = "pass" if rows else empty_status
    return status, blocking, counts


def _empty_report(rows_key: str) -> dict[str, Any]:
    return {
        "status": "not_applicable",
        "blocking": False,
        "counts": dict(_EMPTY_COUNTS),
        rows_key: [],
    }


def _feature_row(feature: dict[str, Any], trusted: bool) -> dict[str, Any]:
    return {
        "id": feature["id"],
        "type": feature["type"],
        "source": feature["source"],
        "trusted": trusted,
        "required": feature["required"],
        "tolerance_mm": feature["tolerance_mm"],
        "note": feature["note"],
    }


def _finish(row: dict[str, Any], feature: dict[str, Any]) -> dict[str, Any]:
    row["blocking"] = row["status"] == "fail" and feature["required"]
    return row


def _hole_feature_row(
    feature: dict[str, Any],
    *,
    holes_payload: dict[str, Any],
    measured_holes: list[dict[str, Any]],
    holes_available: bool,
    trusted: bool,
) -> dict[str, Any]:
    row = _feature_row(feature, trusted)
    nominal = float(feature["diameter_mm"])
    expected = int(feature["count"])
    position = feature.get("position_mm")
    position_tolerance = float(feature.get("position_tolerance_mm", 0.5))
    matches = [
        item
        for item in measured_holes
        if abs(float(item.get("diameter_mm", 0.0)) - nominal) <= feature["tolerance_mm"] + 1e-9
    ]
    # Nearest hole to the declared position, among holes with the right diameter.
    nearest: dict[str, Any] | None = None
    nearest_error: float | None = None
    if holes_available and position is not None:
        for item in matches:
            point = item.get("position_mm")
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            error = math.hypot(
                float(point[0]) - float(position[0]), float(point[1]) - float(position[1])
            )
            if nearest_error is None or error < nearest_error:
                nearest, nearest_error = item, error
    if not holes_available:
        actual_count: int | None = None
        matched: list[dict[str, Any]] = []
    elif position is None:
        actual_count, matched = len(matches), matches
    elif nearest_error is not None and nearest_error <= position_tolerance:
        actual_count, matched = 1, [nearest]
    else:
        actual_count, matched = 0, []
    row.update(
        {
            "nominal_mm": nominal,
            "expected_count": expected,
            "actual_count": actual_count,
            "actual_diameters_mm": sorted(
                {round(float(item.get("diameter_mm", 0.0)), 3) for item in matched}
            ),
            "depth_mm": (
                round(sum(float(item.get("depth_mm", 0.0)) for item in matched) / len(matched), 3)
                if matched
                else None
            ),
        }
    )
    if position is not None:
        row["position_mm"] = [round(float(position[0]), 3), round(float(position[1]), 3)]
        row["position_tolerance_mm"] = round(position_tolerance, 3)
        point = nearest.get("position_mm") if nearest else None
        row["measured_position_mm"] = (
            [round(float(point[0]), 3), round(float(point[1]), 3)]
            if isinstance(point, (list, tuple)) and len(point) >= 2
            else None
        )
        row["position_error_mm"] = (
            round(float(nearest_error), 3) if nearest_error is not None else None
        )
    if not holes_available:
        row["status"] = "needs_evidence"
        row["error"] = None
        row["detail"] = str(
            holes_payload.get("reason")
            or "hole measurement unavailable; rebuild the revision or install an engine "
            "(`print3d engines install build123d`)"
        )
    else:
        row["error"] = actual_count - expected
        if position is not None:
            if actual_count:
                row["status"] = "pass"
                row["detail"] = (
                    f"found {nominal:g} mm hole at "
                    f"[{position[0]:g}, {position[1]:g}] within {position_tolerance:g} mm"
                )
            else:
                row["status"] = "fail" if trusted else "warn"
                if nearest is not None and nearest_error is not None:
                    row["detail"] = (
                        f"nearest {nominal:g} mm hole is {nearest_error:.2f} mm from "
                        f"[{position[0]:g}, {position[1]:g}] (tolerance {position_tolerance:g} mm)"
                    )
                else:
                    row["detail"] = (
                        f"no {nominal:g} mm hole found near [{position[0]:g}, {position[1]:g}]"
                    )
        elif actual_count < expected:
            row["status"] = "fail" if trusted else "warn"
            row["detail"] = f"found {actual_count} hole(s) of {nominal:g} mm, expected {expected}"
        elif actual_count > expected:
            row["status"] = "warn"
            row["detail"] = (
                f"found {actual_count} hole(s), expected {expected}; extra holes may be intentional"
            )
        else:
            row["status"] = "pass"
            row["detail"] = f"found {actual_count} hole(s) of {nominal:g} mm"
    return _finish(row, feature)


def _wall_feature_row(
    feature: dict[str, Any], *, walls: dict[str, Any], trusted: bool
) -> dict[str, Any]:
    row = _feature_row(feature, trusted)
    minimum = float(feature["min_mm"])
    measured = walls.get("p5_wall_mm", walls.get("min_wall_mm"))
    row.update({"nominal_mm": minimum, "actual": measured})
    if measured is None:
        row["status"] = "needs_evidence"
        row["error"] = None
        row["detail"] = "wall thickness measurement unavailable"
    else:
        value = float(measured)
        row["actual"] = _round(value)
        row["error"] = _round(value - minimum)
        if value + 1e-9 >= minimum - feature["tolerance_mm"]:
            row["status"] = "pass"
            row["detail"] = f"p5 wall {value:.2f} mm >= {minimum:g} mm"
        else:
            row["status"] = "fail" if trusted else "warn"
            row["detail"] = f"p5 wall {value:.2f} mm < {minimum:g} mm"
    return _finish(row, feature)


def feature_report(spec: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any]:
    """Compare declared holes/walls with measured features.

    Holes are matched by diameter within tolerance; wall thickness uses the
    conservative p5 of the ray-cast distribution.  Missing measurements are
    ``needs_evidence`` rather than ``fail``: a missing probe is not a bad part.
    """

    holes_payload = actual.get("holes") or {}
    holes_available = bool(holes_payload.get("available", holes_payload.get("ok")))
    measured_holes = holes_payload.get("holes") or []
    walls = actual.get("walls") or {}
    rows: list[dict[str, Any]] = []
    for feature in spec.get("features", []):
        trusted = feature["source"] in TRUSTED_SOURCES
        if feature["type"] == "hole":
            row = _hole_feature_row(
                feature,
                holes_payload=holes_payload,
                measured_holes=measured_holes,
                holes_available=holes_available,
                trusted=trusted,
            )
        else:
            row = _wall_feature_row(feature, walls=walls, trusted=trusted)
        rows.append(row)

    status, blocking, counts = _summarise_rows(rows, empty_status="not_applicable")
    return {"status": status, "blocking": blocking, "counts": counts, "features": rows}


def validation_report(
    spec: dict[str, Any], actual: dict[str, Any], *, actual_source: str
) -> dict[str, Any]:
    """Full evidence package; dimensions and features are independent gates."""

    info = PROFILE_INFO[spec["profile"]]
    dimensions = (
        dimension_report(spec, actual) if spec["dimensions"] else _empty_report("dimensions")
    )
    features = feature_report(spec, actual) if spec.get("features") else _empty_report("features")

    statuses = {dimensions["status"], features["status"]}
    status = next((name for name in ("fail", "needs_evidence", "warn") if name in statuses), None)
    if status is None:
        status = "not_applicable" if statuses == {"not_applicable"} else "pass"
    blocking = dimensions["blocking"] or features["blocking"]

    visual_required = bool(spec["visual"].get("required"))
    remaining: list[str] = []
    if visual_required:
        remaining.append("model_likeness")
    if info["human_review"]:
        remaining.append("human_review")
    if features["status"] == "needs_evidence":
        remaining.append("feature_measurements")
    complete = status in {"pass", "not_applicable"} and not remaining
    holes = actual.get("holes") or {}
    walls = actual.get("walls") or {}
    return {
        "profile": spec["profile"],
        "profile_label": info["label"],
        "status": status,
        "blocking": blocking,
        "complete": complete,
        "dimensions_passed": dimensions["status"] in {"pass", "not_applicable"},
        "summary": dimensions["counts"],
        "features_summary": features["counts"],
        "dimensions": dimensions["dimensions"],
        "features": features["features"],
        "visual_required": visual_required,
        "remaining_evidence": remaining,
        "evidence": {
            "actual_source": actual_source,
            "bbox_mm": actual.get("bbox_mm"),
            "volume_cm3": actual.get("volume_cm3"),
            "triangles": actual.get("triangles"),
            "holes": {
                "available": bool(holes.get("available", holes.get("ok"))),
                "count": len(holes.get("holes") or []),
            },
            "walls": {
                "available": bool(walls.get("available")),
                "p5_wall_mm": walls.get("p5_wall_mm"),
            },
        },
        "hint": _validation_hint(spec, status, remaining),
    }


_HINTS = {
    "fail": (
        "At least one trusted dimension is outside tolerance. Fix the model or "
        "correct an unsupported nominal value; do not widen the tolerance without evidence."
    ),
    "needs_evidence": (
        "The model is built, but some required dimensions or measurements are missing. "
        "Use a supported bbox/volume measure or record the missing evidence explicitly."
    ),
    "warn": (
        "Only advisory dimensions missed tolerance. Treat this as a warning, not proof "
        "of accuracy; list/x/y values need independent measurement."
    ),
}


def _validation_hint(spec: dict[str, Any], status: str, remaining: list[str]) -> str:
    info = PROFILE_INFO[spec["profile"]]
    if status in _HINTS:
        return _HINTS[status]
    if remaining:
        return f"Dimension gate satisfied. Still required: {', '.join(remaining)}. " + str(
            info["hint"]
        )
    return str(info["hint"])
