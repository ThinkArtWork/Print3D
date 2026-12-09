"""Task profile specifications, normalisation and deterministic hashes."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from .errors import InvalidArgument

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


def _normalise_dimensions(raw: dict[str, Any], seen: set[str]) -> list[dict[str, Any]]:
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

    return dimensions


def _normalise_features(raw: dict[str, Any], seen: set[str]) -> list[dict[str, Any]]:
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

    return features


def _normalise_visual(raw: dict[str, Any], profile: str) -> dict[str, Any]:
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

    return visual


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

    seen: set[str] = set()
    dimensions = _normalise_dimensions(raw, seen)
    features = _normalise_features(raw, seen)
    visual = _normalise_visual(raw, profile)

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
