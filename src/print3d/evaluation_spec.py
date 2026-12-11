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

_DIMENSION_FIELDS = frozenset(
    {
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
)
_FEATURE_COMMON_FIELDS = frozenset({"id", "type", "tolerance_mm", "source", "required", "note"})
_HOLE_FIELDS = _FEATURE_COMMON_FIELDS | {
    "diameter_mm",
    "count",
    "position_mm",
    "position_tolerance_mm",
}
_WALL_FIELDS = _FEATURE_COMMON_FIELDS | {"min_mm"}
_VISUAL_FIELDS = frozenset({"view", "mm_per_px", "required", "mask_file"})
_SPEC_FIELDS = frozenset({"schema_version", "profile", "dimensions", "features", "visual", "notes"})
_DIMENSION_HINT = (
    "Allowed dimension fields: id, measure, nominal_mm, tolerance_mm, source, required, note."
)
_FEATURE_HINT = (
    "Hole features take diameter_mm/count/position_mm; wall features take min_mm. "
    "Common fields: id, type, tolerance_mm, source, required, note."
)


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


def _positive(value: float, name: str) -> float:
    if value <= 0:
        raise InvalidArgument(f"{name} must be greater than zero")
    return value


def _items(raw: dict[str, Any], key: str) -> list[Any]:
    items = raw.get(key, [])
    if not isinstance(items, list):
        raise InvalidArgument(f"spec.{key} must be a list")
    return items


def _object(item: Any, label: str) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise InvalidArgument(f"{label} must be an object")
    return item


def _unknown_fields(item: dict[str, Any], allowed: frozenset[str], label: str, hint: str) -> None:
    unknown = sorted(set(item) - allowed)
    if unknown:
        raise InvalidArgument(f"{label} has unknown field(s): {', '.join(unknown)}", hint=hint)


def _identifier(item: dict[str, Any], label: str, seen: set[str], hint: str, duplicate: str) -> str:
    value = item.get("id")
    if not isinstance(value, str) or not DIMENSION_ID_RE.fullmatch(value):
        raise InvalidArgument(f"{label}.id is invalid", hint=hint, details={"id": value})
    if value in seen:
        raise InvalidArgument(f"{duplicate} id: {value}")
    seen.add(value)
    return value


def _source(item: dict[str, Any], label: str) -> str:
    source = item.get("source", "assumed")
    if source not in EVIDENCE_SOURCES:
        raise InvalidArgument(
            f"{label}.source is invalid: {source!r}",
            hint=f"Use one of: {', '.join(sorted(EVIDENCE_SOURCES))}.",
        )
    return source


def _required(item: dict[str, Any], label: str) -> bool:
    required = item.get("required", True)
    if not isinstance(required, bool):
        raise InvalidArgument(f"{label}.required must be true or false")
    return required


def _note(item: dict[str, Any], label: str) -> str:
    note = item.get("note", "")
    if not isinstance(note, str):
        raise InvalidArgument(f"{label}.note must be a string")
    return note


def _measure(item: dict[str, Any], label: str) -> str:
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
    return measure


def _normalise_dimensions(raw: dict[str, Any]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    dimensions: list[dict[str, Any]] = []
    for index, item in enumerate(_items(raw, "dimensions")):
        label = f"spec.dimensions[{index}]"
        item = _object(item, label)
        _unknown_fields(item, _DIMENSION_FIELDS, label, _DIMENSION_HINT)
        dimension_id = _identifier(
            item,
            label,
            seen,
            "Use a short identifier such as width or hole_pitch.",
            "Duplicate dimension",
        )
        measure = _measure(item, label)
        nominal = _positive(
            _number(item.get("nominal_mm", item.get("nominal")), f"{label}.nominal_mm"),
            f"{label}.nominal_mm",
        )
        tolerance = _positive(
            _number(item.get("tolerance_mm", item.get("tolerance")), f"{label}.tolerance_mm"),
            f"{label}.tolerance_mm",
        )
        dimensions.append(
            {
                "id": dimension_id,
                "measure": measure,
                "nominal_mm": nominal,
                "tolerance_mm": tolerance,
                "source": _source(item, label),
                "required": _required(item, label),
                "note": _note(item, label),
            }
        )
    return dimensions


def _hole_fields(item: dict[str, Any], label: str) -> dict[str, Any]:
    diameter = _positive(
        _number(item.get("diameter_mm"), f"{label}.diameter_mm"), f"{label}.diameter_mm"
    )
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
            item.get("position_tolerance_mm", 0.5), f"{label}.position_tolerance_mm"
        )
        if position_tolerance < 0:
            raise InvalidArgument(f"{label}.position_tolerance_mm must be zero or greater")
    return {
        "diameter_mm": diameter,
        "count": count,
        "position_mm": position,
        "position_tolerance_mm": position_tolerance,
    }


def _normalise_features(raw: dict[str, Any], seen: set[str]) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for index, item in enumerate(_items(raw, "features")):
        label = f"spec.features[{index}]"
        item = _object(item, label)
        feature_type = item.get("type")
        if feature_type not in FEATURE_TYPES:
            raise InvalidArgument(
                f"{label}.type is invalid: {feature_type!r}",
                hint="Use type 'hole' or 'wall'.",
            )
        _unknown_fields(
            item,
            _HOLE_FIELDS if feature_type == "hole" else _WALL_FIELDS,
            label,
            _FEATURE_HINT,
        )
        feature_id = _identifier(
            item,
            label,
            seen,
            "Use a short identifier such as m3_holes or side_wall.",
            "Duplicate dimension or feature",
        )
        source = _source(item, label)
        required = _required(item, label)
        tolerance = _positive(
            _number(item.get("tolerance_mm", 0.1), f"{label}.tolerance_mm"),
            f"{label}.tolerance_mm",
        )
        note = _note(item, label)
        feature: dict[str, Any] = {
            "id": feature_id,
            "type": feature_type,
            "tolerance_mm": tolerance,
            "source": source,
            "required": required,
            "note": note,
        }
        if feature_type == "hole":
            feature.update(_hole_fields(item, label))
        else:
            feature["min_mm"] = _positive(
                _number(item.get("min_mm"), f"{label}.min_mm"), f"{label}.min_mm"
            )
        features.append(feature)
    return features


def _normalise_visual(raw: dict[str, Any], profile: str) -> dict[str, Any]:
    required_default = bool(PROFILE_INFO[profile]["visual"])
    visual_raw = raw.get("visual")
    if visual_raw is None:
        return {
            "view": "front",
            "mm_per_px": 0.0,
            "required": required_default,
            "mask_file": "",
        }
    if not isinstance(visual_raw, dict):
        raise InvalidArgument("spec.visual must be an object")
    _unknown_fields(
        visual_raw,
        _VISUAL_FIELDS,
        "spec.visual",
        "Allowed visual fields: view, mm_per_px, required, mask_file.",
    )
    view = visual_raw.get("view", "front")
    if view not in VISUAL_VIEWS:
        raise InvalidArgument(
            f"Unknown visual view: {view!r}",
            hint=f"Use one of: {', '.join(sorted(VISUAL_VIEWS))}.",
        )
    mm_per_px = _number(visual_raw.get("mm_per_px", 0.0), "spec.visual.mm_per_px")
    if mm_per_px < 0:
        raise InvalidArgument("spec.visual.mm_per_px must be zero or greater")
    required = visual_raw.get("required")
    if required is None:
        required = required_default
    if not isinstance(required, bool):
        raise InvalidArgument("spec.visual.required must be true or false")
    mask_file = visual_raw.get("mask_file", "")
    if not isinstance(mask_file, str):
        raise InvalidArgument("spec.visual.mask_file must be a string")
    return {"view": view, "mm_per_px": mm_per_px, "required": required, "mask_file": mask_file}


def normalise_spec(raw: Any) -> dict[str, Any]:
    """Validate and normalise a spec; return a JSON-safe dict with defaults."""

    if not isinstance(raw, dict):
        raise InvalidArgument(
            "spec must be a JSON object",
            hint="Pass a dict with profile and dimensions, or use spec_path.",
        )
    unknown = sorted(set(raw) - _SPEC_FIELDS)
    if unknown:
        raise InvalidArgument(
            f"Unknown spec field(s): {', '.join(unknown)}",
            hint=f"Allowed top-level fields: {', '.join(sorted(_SPEC_FIELDS))}.",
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
    dimensions = _normalise_dimensions(raw)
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
