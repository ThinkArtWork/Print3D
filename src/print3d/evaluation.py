"""Task profiles, revision specs and named dimension checks.

The image-to-model loop already has *eyes* (``model_preview``) and
printability checks, but no machine-readable contract for the two questions
that decide whether a model is usable:

* which dimensions matter, how large they are and how much error is allowed;
* whether a check is blocking, advisory, or merely missing evidence.

This module deliberately stays small.  A spec is normalised JSON stored next to
``model.py``; ``model_validate`` measures the built STL and compares it with the
declared dimensions.  Only axis-aligned bbox extents and volume are supported
in v1.  Holes, wall thickness and assembly clearances need dedicated probes and
must not be inferred from a bbox.

The evidence model and validation workflow were developed with reference to
mfranzon/print3d (MIT), revision 392618250977311771607bb3dd854aa89cdae1bf.
See the repository NOTICE for the upstream copyright and license.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from .errors import InvalidArgument
from .preview import load_stl

SPEC_SCHEMA_VERSION = 2
SUPPORTED_SPEC_VERSIONS = {1, 2}
SPEC_FILE = "spec.json"
MASK_FILE = "mask.png"

PROFILE_INFO: dict[str, dict[str, Any]] = {
    "concept": {
        "label": "Concept shape",
        "dimensions": False,
        "visual": False,
        "human_review": True,
        "hint": "Concept tasks are judged by a human or the host model; no size gate is applied.",
    },
    "photo_replica_planar": {
        "label": "Photo replica (planar, measured)",
        "dimensions": True,
        "visual": True,
        "human_review": True,
        "hint": "Needs a known scale, a confirmed view and a reference mask for visual evidence.",
    },
    "organic_reference": {
        "label": "Organic / sculpted reference",
        "dimensions": False,
        "visual": True,
        "human_review": True,
        "hint": "Use multi-view likeness as diagnostic evidence; final acceptance is human.",
    },
    "parametric_part": {
        "label": "Parametric engineering part",
        "dimensions": True,
        "visual": False,
        "human_review": False,
        "hint": "Named dimensions are the gate; also review watertightness and printability.",
    },
    "assembly": {
        "label": "Assembly / mating parts",
        "dimensions": True,
        "visual": False,
        "human_review": True,
        "hint": (
            "Bbox checks do not prove a fit. Pair this with a coupon or physical "
            "assembly check; dedicated fit probes are deferred."
        ),
    },
}

MEASUREMENTS = {
    "bbox_x": "axis-aligned X extent, mm",
    "bbox_y": "axis-aligned Y extent, mm",
    "bbox_z": "axis-aligned Z extent, mm",
    "bbox_max": "largest axis-aligned extent, mm",
    "bbox_min": "smallest axis-aligned extent, mm",
    "volume_cm3": "enclosed mesh volume, cm^3",
}
MEASUREMENT_ALIASES = {
    "width": "bbox_x",
    "depth": "bbox_y",
    "height": "bbox_z",
    "max_extent": "bbox_max",
    "min_extent": "bbox_min",
    "volume": "volume_cm3",
}
EVIDENCE_SOURCES = {"measured", "user", "listing", "assumed"}
TRUSTED_SOURCES = {"measured", "user"}
DIMENSION_ID_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.-]{0,63}$")
VISUAL_VIEWS = {"iso", "front", "top", "bottom", "right", "left", "back"}
FEATURE_TYPES = {"hole", "wall"}


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise InvalidArgument(f"{name} must be a number", details={"value": value})
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidArgument(f"{name} must be a number", details={"value": value}) from exc
    if not math.isfinite(number):
        raise InvalidArgument(f"{name} must be finite", details={"value": value})
    return number


def normalise_spec(raw: Any) -> dict[str, Any]:
    """Validate and normalise a spec; return a JSON-safe dict with defaults."""

    if not isinstance(raw, dict):
        raise InvalidArgument(
            "spec must be a JSON object",
            hint="Pass a dict with profile and dimensions, or use spec_path.",
        )
    allowed = {"schema_version", "profile", "dimensions", "features", "visual", "notes"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise InvalidArgument(
            f"Unknown spec field(s): {', '.join(unknown)}",
            hint=f"Allowed top-level fields: {', '.join(sorted(allowed))}.",
        )

    schema_version = raw.get("schema_version", SPEC_SCHEMA_VERSION)
    if schema_version not in SUPPORTED_SPEC_VERSIONS:
        raise InvalidArgument(
            f"Unsupported spec schema_version: {schema_version!r}",
            hint=(
                "This Print3D build understands schema_version "
                f"{SPEC_SCHEMA_VERSION} (and upgrades v1 specs)."
            ),
        )

    profile = raw.get("profile")
    if profile not in PROFILE_INFO:
        raise InvalidArgument(
            f"Unknown task profile: {profile!r}",
            hint=f"Use one of: {', '.join(sorted(PROFILE_INFO))}.",
        )

    dimensions_raw = raw.get("dimensions", [])
    if not isinstance(dimensions_raw, list):
        raise InvalidArgument("spec.dimensions must be a list")
    dimensions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(dimensions_raw):
        label = f"spec.dimensions[{index}]"
        if not isinstance(item, dict):
            raise InvalidArgument(f"{label} must be an object")
        dimension_allowed = {
            "id",
            "measure",
            "kind",
            "nominal_mm",
            "nominal",
            "tolerance_mm",
            "tolerance",
            "source",
            "required",
            "note",
        }
        dimension_unknown = sorted(set(item) - dimension_allowed)
        if dimension_unknown:
            raise InvalidArgument(
                f"{label} has unknown field(s): {', '.join(dimension_unknown)}",
                hint=(
                    "Allowed dimension fields: id, measure, nominal_mm, "
                    "tolerance_mm, source, required, note."
                ),
            )
        dimension_id = item.get("id")
        if not isinstance(dimension_id, str) or not DIMENSION_ID_RE.fullmatch(dimension_id):
            raise InvalidArgument(
                f"{label}.id is invalid",
                hint="Use a short identifier such as width or hole_pitch.",
                details={"id": dimension_id},
            )
        if dimension_id in seen:
            raise InvalidArgument(f"Duplicate dimension id: {dimension_id}")
        seen.add(dimension_id)

        measure = item.get("measure", item.get("kind"))
        if not isinstance(measure, str) or not measure:
            raise InvalidArgument(
                f"{label}.measure is required",
                hint=f"Supported measures: {', '.join(MEASUREMENTS)}.",
            )
        measure = MEASUREMENT_ALIASES.get(measure.lower(), measure.lower())
        if measure not in MEASUREMENTS:
            raise InvalidArgument(
                f"Unsupported measure: {measure!r}",
                hint=(
                    f"Supported measures: {', '.join(MEASUREMENTS)}. "
                    "Holes and wall thickness need a dedicated probe and are not bbox checks."
                ),
            )

        nominal = _number(item.get("nominal_mm", item.get("nominal")), f"{label}.nominal_mm")
        if nominal <= 0:
            raise InvalidArgument(f"{label}.nominal_mm must be greater than zero")
        tolerance = _number(
            item.get("tolerance_mm", item.get("tolerance")), f"{label}.tolerance_mm"
        )
        if tolerance <= 0:
            raise InvalidArgument(f"{label}.tolerance_mm must be greater than zero")

        source = item.get("source", "assumed")
        if source not in EVIDENCE_SOURCES:
            raise InvalidArgument(
                f"{label}.source is invalid: {source!r}",
                hint=f"Use one of: {', '.join(sorted(EVIDENCE_SOURCES))}.",
            )
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise InvalidArgument(f"{label}.required must be true or false")
        note = item.get("note", "")
        if not isinstance(note, str):
            raise InvalidArgument(f"{label}.note must be a string")

        dimensions.append(
            {
                "id": dimension_id,
                "measure": measure,
                "nominal_mm": nominal,
                "tolerance_mm": tolerance,
                "source": source,
                "required": required,
                "note": note,
            }
        )

    features_raw = raw.get("features", [])
    if not isinstance(features_raw, list):
        raise InvalidArgument("spec.features must be a list")
    features: list[dict[str, Any]] = []
    for index, item in enumerate(features_raw):
        label = f"spec.features[{index}]"
        if not isinstance(item, dict):
            raise InvalidArgument(f"{label} must be an object")
        feature_type = item.get("type")
        if feature_type not in FEATURE_TYPES:
            raise InvalidArgument(
                f"{label}.type is invalid: {feature_type!r}",
                hint="Use type 'hole' or 'wall'.",
            )
        common_allowed = {"id", "type", "tolerance_mm", "source", "required", "note"}
        if feature_type == "hole":
            feature_allowed = common_allowed | {
                "diameter_mm",
                "count",
                "position_mm",
                "position_tolerance_mm",
            }
        else:
            feature_allowed = common_allowed | {"min_mm"}
        feature_unknown = sorted(set(item) - feature_allowed)
        if feature_unknown:
            raise InvalidArgument(
                f"{label} has unknown field(s): {', '.join(feature_unknown)}",
                hint=(
                    "Hole features take diameter_mm/count/position_mm; wall features "
                    "take min_mm. Common fields: id, type, tolerance_mm, source, "
                    "required, note."
                ),
            )
        feature_id = item.get("id")
        if not isinstance(feature_id, str) or not DIMENSION_ID_RE.fullmatch(feature_id):
            raise InvalidArgument(
                f"{label}.id is invalid",
                hint="Use a short identifier such as m3_holes or side_wall.",
                details={"id": feature_id},
            )
        if feature_id in seen:
            raise InvalidArgument(f"Duplicate dimension or feature id: {feature_id}")
        seen.add(feature_id)
        source = item.get("source", "assumed")
        if source not in EVIDENCE_SOURCES:
            raise InvalidArgument(
                f"{label}.source is invalid: {source!r}",
                hint=f"Use one of: {', '.join(sorted(EVIDENCE_SOURCES))}.",
            )
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise InvalidArgument(f"{label}.required must be true or false")
        tolerance = _number(item.get("tolerance_mm", 0.1), f"{label}.tolerance_mm")
        if tolerance <= 0:
            raise InvalidArgument(f"{label}.tolerance_mm must be greater than zero")
        note = item.get("note", "")
        if not isinstance(note, str):
            raise InvalidArgument(f"{label}.note must be a string")
        feature: dict[str, Any] = {
            "id": feature_id,
            "type": feature_type,
            "tolerance_mm": tolerance,
            "source": source,
            "required": required,
            "note": note,
        }
        if feature_type == "hole":
            diameter = _number(item.get("diameter_mm"), f"{label}.diameter_mm")
            if diameter <= 0:
                raise InvalidArgument(f"{label}.diameter_mm must be greater than zero")
            count = item.get("count", 1)
            if isinstance(count, bool) or not isinstance(count, int) or count < 1:
                raise InvalidArgument(f"{label}.count must be a positive integer")
            position = item.get("position_mm")
            position_tolerance = 0.5
            if position is not None:
                if count != 1:
                    raise InvalidArgument(
                        f"{label}.position_mm requires count = 1",
                        hint="Use one hole feature per positioned hole, or drop position_mm for a pattern count.",
                    )
                if not isinstance(position, (list, tuple)) or len(position) != 2:
                    raise InvalidArgument(
                        f"{label}.position_mm must be [x, y]",
                        details={"position_mm": position},
                    )
                position = [
                    _number(position[0], f"{label}.position_mm[0]"),
                    _number(position[1], f"{label}.position_mm[1]"),
                ]
                position_tolerance = _number(
                    item.get("position_tolerance_mm", 0.5),
                    f"{label}.position_tolerance_mm",
                )
                if position_tolerance < 0:
                    raise InvalidArgument(f"{label}.position_tolerance_mm must be zero or greater")
            feature.update(
                {
                    "diameter_mm": diameter,
                    "count": count,
                    "position_mm": position,
                    "position_tolerance_mm": position_tolerance,
                }
            )
        else:
            minimum = _number(item.get("min_mm"), f"{label}.min_mm")
            if minimum <= 0:
                raise InvalidArgument(f"{label}.min_mm must be greater than zero")
            feature["min_mm"] = minimum
        features.append(feature)

    visual_raw = raw.get("visual")
    visual: dict[str, Any] = {}
    if visual_raw is not None:
        if not isinstance(visual_raw, dict):
            raise InvalidArgument("spec.visual must be an object")
        visual_allowed = {"view", "mm_per_px", "required", "mask_file"}
        visual_unknown = sorted(set(visual_raw) - visual_allowed)
        if visual_unknown:
            raise InvalidArgument(
                f"spec.visual has unknown field(s): {', '.join(visual_unknown)}",
                hint="Allowed visual fields: view, mm_per_px, required, mask_file.",
            )
        view = visual_raw.get("view", "front")
        if view not in VISUAL_VIEWS:
            raise InvalidArgument(
                f"Unknown visual view: {view!r}",
                hint=f"Use one of: {', '.join(sorted(VISUAL_VIEWS))}.",
            )
        mm_per_px = visual_raw.get("mm_per_px", 0.0)
        mm_per_px = _number(mm_per_px, "spec.visual.mm_per_px")
        if mm_per_px < 0:
            raise InvalidArgument("spec.visual.mm_per_px must be zero or greater")
        required = visual_raw.get("required")
        if required is None:
            required = bool(PROFILE_INFO[profile]["visual"])
        if not isinstance(required, bool):
            raise InvalidArgument("spec.visual.required must be true or false")
        mask_file = visual_raw.get("mask_file", "")
        if not isinstance(mask_file, str):
            raise InvalidArgument("spec.visual.mask_file must be a string")
        visual = {
            "view": view,
            "mm_per_px": mm_per_px,
            "required": required,
            "mask_file": mask_file,
        }
    else:
        visual = {
            "view": "front",
            "mm_per_px": 0.0,
            "required": bool(PROFILE_INFO[profile]["visual"]),
            "mask_file": "",
        }

    notes = raw.get("notes", "")
    if not isinstance(notes, str):
        raise InvalidArgument("spec.notes must be a string")

    if PROFILE_INFO[profile]["dimensions"] and not dimensions and not features:
        raise InvalidArgument(
            f"Profile {profile!r} requires at least one named dimension or feature",
            hint=(
                "Add a bbox_x/bbox_y/bbox_z/volume_cm3 dimension, a hole/wall feature, "
                "or use the concept profile."
            ),
        )

    return {
        "schema_version": SPEC_SCHEMA_VERSION,
        "profile": profile,
        "dimensions": dimensions,
        "features": features,
        "visual": visual,
        "notes": notes,
    }


def spec_sha256(spec: dict[str, Any]) -> str:
    payload = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_spec_file(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InvalidArgument(
            f"Cannot read spec JSON: {path.name}",
            hint="The file must contain one JSON object.",
        ) from exc
    return normalise_spec(raw)


def measure_model(path: str | Path) -> dict[str, Any]:
    """Measure the built STL.  This is artifact truth, not script PARAMS truth."""

    triangles = load_stl(path)
    vertices = triangles.reshape(-1, 3)
    low = vertices.min(axis=0)
    high = vertices.max(axis=0)
    extent = high - low
    volume_cm3: float | None = None
    try:
        signed = float(
            (triangles[:, 0] * np.cross(triangles[:, 1], triangles[:, 2])).sum() / 6.0
        )
        if abs(signed) > 1e-9:
            volume_cm3 = abs(signed) / 1000.0
    except (TypeError, ValueError):
        volume_cm3 = None
    return {
        "bbox_mm": [round(float(value), 3) + 0.0 for value in extent],
        "bbox_min_mm": [round(float(value), 3) + 0.0 for value in low],
        "bbox_max_mm": [round(float(value), 3) + 0.0 for value in high],
        "volume_cm3": (
            round(float(volume_cm3), 3) + 0.0 if volume_cm3 is not None else None
        ),
        "triangles": int(len(triangles)),
    }


def _actual_for(measure: str, actual: dict[str, Any]) -> float | None:
    bbox = actual.get("bbox_mm") or []
    if measure == "bbox_x" and len(bbox) == 3:
        return float(bbox[0])
    if measure == "bbox_y" and len(bbox) == 3:
        return float(bbox[1])
    if measure == "bbox_z" and len(bbox) == 3:
        return float(bbox[2])
    if measure == "bbox_max" and len(bbox) == 3:
        return max(float(item) for item in bbox)
    if measure == "bbox_min" and len(bbox) == 3:
        return min(float(item) for item in bbox)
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
            status = "needs_evidence"
            error = None
            relative_pct = None
        else:
            error = measured - nominal
            relative_pct = (error / nominal * 100.0) if nominal else None
            within = abs(error) <= tolerance + 1e-9
            if within:
                status = "pass"
            elif source in TRUSTED_SOURCES:
                status = "fail"
            else:
                status = "warn"
        blocking = status == "fail" and dimension["required"]
        rows.append(
            {
                "id": dimension["id"],
                "measure": dimension["measure"],
                "nominal_mm": nominal,
                "tolerance_mm": tolerance,
                "actual": round(measured, 3) + 0.0 if measured is not None else None,
                "error_mm": round(error, 3) + 0.0 if error is not None else None,
                "relative_error_pct": (
                    round(relative_pct, 2) + 0.0 if relative_pct is not None else None
                ),
                "source": source,
                "trusted": source in TRUSTED_SOURCES,
                "required": dimension["required"],
                "status": status,
                "blocking": blocking,
                "note": dimension["note"],
            }
        )

    counts = {
        "total": len(rows),
        "pass": sum(row["status"] == "pass" for row in rows),
        "fail": sum(row["status"] == "fail" for row in rows),
        "warn": sum(row["status"] == "warn" for row in rows),
        "needs_evidence": sum(row["status"] == "needs_evidence" for row in rows),
    }
    blocking = any(row["blocking"] for row in rows)
    required_missing = any(
        row["status"] == "needs_evidence" and row["required"] for row in rows
    )
    if blocking:
        status = "fail"
    elif required_missing:
        status = "needs_evidence"
    elif counts["warn"] or counts["fail"]:
        status = "warn"
    else:
        status = "pass"
    return {
        "status": status,
        "blocking": blocking,
        "counts": counts,
        "dimensions": rows,
    }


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
        source = feature["source"]
        trusted = source in TRUSTED_SOURCES
        row: dict[str, Any] = {
            "id": feature["id"],
            "type": feature["type"],
            "source": source,
            "trusted": trusted,
            "required": feature["required"],
            "tolerance_mm": feature["tolerance_mm"],
            "note": feature["note"],
        }
        if feature["type"] == "hole":
            nominal = float(feature["diameter_mm"])
            expected = int(feature["count"])
            position = feature.get("position_mm")
            position_tolerance = float(feature.get("position_tolerance_mm", 0.5))
            matches = [
                item
                for item in measured_holes
                if abs(float(item.get("diameter_mm", 0.0)) - nominal)
                <= feature["tolerance_mm"] + 1e-9
            ]
            nearest = None
            nearest_error = None
            matched: list[dict[str, Any]] = []
            actual_count: int | None
            if not holes_available:
                actual_count = None
            elif position is not None:
                for item in matches:
                    point = item.get("position_mm")
                    if not isinstance(point, (list, tuple)) or len(point) < 2:
                        continue
                    error = math.hypot(
                        float(point[0]) - float(position[0]),
                        float(point[1]) - float(position[1]),
                    )
                    if nearest_error is None or error < nearest_error:
                        nearest = item
                        nearest_error = error
                if nearest is not None and nearest_error is not None and nearest_error <= position_tolerance:
                    matched = [nearest]
                    actual_count = 1
                else:
                    actual_count = 0
            else:
                matched = matches
                actual_count = len(matches)
            row.update(
                {
                    "nominal_mm": nominal,
                    "expected_count": expected,
                    "actual_count": actual_count,
                    "actual_diameters_mm": sorted(
                        {
                            round(float(item.get("diameter_mm", 0.0)), 3)
                            for item in matched
                        }
                    ),
                    "depth_mm": (
                        round(
                            sum(float(item.get("depth_mm", 0.0)) for item in matched)
                            / len(matched),
                            3,
                        )
                        if matched
                        else None
                    ),
                }
            )
            if position is not None:
                row["position_mm"] = [round(float(position[0]), 3), round(float(position[1]), 3)]
                row["position_tolerance_mm"] = round(position_tolerance, 3)
                measured_point = nearest.get("position_mm") if nearest else None
                row["measured_position_mm"] = (
                    [round(float(measured_point[0]), 3), round(float(measured_point[1]), 3)]
                    if isinstance(measured_point, (list, tuple)) and len(measured_point) >= 2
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
                    or "hole measurement unavailable; rebuild the revision or add the CAD extra"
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
                                f"no {nominal:g} mm hole found near "
                                f"[{position[0]:g}, {position[1]:g}]"
                            )
                elif actual_count < expected:
                    row["status"] = "fail" if trusted else "warn"
                    row["detail"] = f"found {actual_count} hole(s) of {nominal:g} mm, expected {expected}"
                elif actual_count > expected:
                    row["status"] = "warn"
                    row["detail"] = f"found {actual_count} hole(s), expected {expected}; extra holes may be intentional"
                else:
                    row["status"] = "pass"
                    row["detail"] = f"found {actual_count} hole(s) of {nominal:g} mm"
        else:
            minimum = float(feature["min_mm"])
            measured = walls.get("p5_wall_mm", walls.get("min_wall_mm"))
            row.update({"nominal_mm": minimum, "actual": measured})
            if measured is None:
                row["status"] = "needs_evidence"
                row["error"] = None
                row["detail"] = "wall thickness measurement unavailable"
            else:
                value = float(measured)
                row["actual"] = round(value, 3) + 0.0
                row["error"] = round(value - minimum, 3) + 0.0
                if value + 1e-9 >= minimum - feature["tolerance_mm"]:
                    row["status"] = "pass"
                    row["detail"] = f"p5 wall {value:.2f} mm >= {minimum:g} mm"
                else:
                    row["status"] = "fail" if trusted else "warn"
                    row["detail"] = f"p5 wall {value:.2f} mm < {minimum:g} mm"
        row["blocking"] = row["status"] == "fail" and feature["required"]
        rows.append(row)

    counts = {
        "total": len(rows),
        "pass": sum(row["status"] == "pass" for row in rows),
        "fail": sum(row["status"] == "fail" for row in rows),
        "warn": sum(row["status"] == "warn" for row in rows),
        "needs_evidence": sum(row["status"] == "needs_evidence" for row in rows),
    }
    blocking = any(row["blocking"] for row in rows)
    if blocking:
        status = "fail"
    elif any(row["status"] == "needs_evidence" and row["required"] for row in rows):
        status = "needs_evidence"
    elif counts["warn"] or counts["fail"]:
        status = "warn"
    else:
        status = "pass" if rows else "not_applicable"
    return {"status": status, "blocking": blocking, "counts": counts, "features": rows}


def validation_report(
    spec: dict[str, Any], actual: dict[str, Any], *, actual_source: str
) -> dict[str, Any]:
    """Full evidence package; dimensions and features are independent gates."""

    info = PROFILE_INFO[spec["profile"]]
    if spec["dimensions"]:
        dimensions = dimension_report(spec, actual)
    else:
        dimensions = {
            "status": "not_applicable",
            "blocking": False,
            "counts": {"total": 0, "pass": 0, "fail": 0, "warn": 0, "needs_evidence": 0},
            "dimensions": [],
        }
    if spec.get("features"):
        features = feature_report(spec, actual)
    else:
        features = {
            "status": "not_applicable",
            "blocking": False,
            "counts": {"total": 0, "pass": 0, "fail": 0, "warn": 0, "needs_evidence": 0},
            "features": [],
        }

    statuses = {dimensions["status"], features["status"]}
    if "fail" in statuses:
        status = "fail"
    elif "needs_evidence" in statuses:
        status = "needs_evidence"
    elif "warn" in statuses:
        status = "warn"
    elif statuses == {"not_applicable"}:
        status = "not_applicable"
    else:
        status = "pass"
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


def _validation_hint(spec: dict[str, Any], status: str, remaining: list[str]) -> str:
    info = PROFILE_INFO[spec["profile"]]
    if status == "fail":
        return (
            "At least one trusted dimension is outside tolerance. Fix the model or "
            "correct an unsupported nominal value; do not widen the tolerance without evidence."
        )
    if status == "needs_evidence":
        return (
            "The model is built, but some required dimensions or measurements are missing. "
            "Use a supported bbox/volume measure or record the missing evidence explicitly."
        )
    if status == "warn":
        return (
            "Only advisory dimensions missed tolerance. Treat this as a warning, not proof "
            "of accuracy; list/x/y values need independent measurement."
        )
    if remaining:
        return f"Dimension gate satisfied. Still required: {', '.join(remaining)}. " + str(
            info["hint"]
        )
    return str(info["hint"])


__all__ = [
    "EVIDENCE_SOURCES",
    "MASK_FILE",
    "MEASUREMENTS",
    "PROFILE_INFO",
    "SPEC_FILE",
    "SPEC_SCHEMA_VERSION",
    "TRUSTED_SOURCES",
    "dimension_report",
    "load_spec_file",
    "measure_model",
    "normalise_spec",
    "spec_sha256",
    "validation_report",
]
