"""Pairwise contact graph for multi-part assemblies.

Each pair is measured with the same STEP/B-rep worker as ``model_fit``: the
minimum surface distance and the common volume are exact for the declared
placement, not a sampled approximation.  The graph is advisory evidence for
"do these parts touch each other"; it is not kinematics or a tolerance study.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .assets import AssetStore
from .errors import InvalidArgument
from .fit import FitResult, run_fit

MIN_PARTS = 2
MAX_PARTS = 6
DEFAULT_GAP_MM = 0.2
CONTACT_EPS_MM3 = 0.001


@dataclass(frozen=True)
class Part:
    asset_id: str
    revision: str
    step: Path


def _specs(parts: Any) -> list[dict[str, str]]:
    if not isinstance(parts, list) or not MIN_PARTS <= len(parts) <= MAX_PARTS:
        raise InvalidArgument(
            f"parts must be a list of {MIN_PARTS}..{MAX_PARTS} objects",
            hint='Use [{"asset_id": "...", "revision": "v001"}, ...].',
        )
    parsed: list[dict[str, str]] = []
    for index, raw in enumerate(parts):
        if not isinstance(raw, dict):
            raise InvalidArgument(f"part {index + 1} must be an object")
        asset_id = str(raw.get("asset_id") or "").strip()
        if not asset_id:
            raise InvalidArgument(f"part {index + 1} is missing asset_id")
        parsed.append({"asset_id": asset_id, "revision": str(raw.get("revision") or "").strip()})
    keys = {(item["asset_id"], item["revision"]) for item in parsed}
    if len(keys) != len(parsed):
        raise InvalidArgument("parts contains the same asset/revision twice")
    return parsed


def resolve_parts(store: AssetStore, parts: Any) -> tuple[list[Part], list[str]]:
    """Resolve asset/revision pairs to STEP files; return (parts, missing labels)."""

    resolved: list[Part] = []
    missing: list[str] = []
    for spec in _specs(parts):
        manifest = store.load(spec["asset_id"])
        revision = spec["revision"] or store.latest_revision(manifest)
        if not revision:
            raise InvalidArgument(
                f"asset {spec['asset_id']!r} has no built revision",
                hint="Build each part first.",
            )
        step = store.revision_dir(spec["asset_id"], revision) / "model.step"
        if not step.is_file():
            missing.append(f"{spec['asset_id']}@{revision}")
        resolved.append(Part(asset_id=spec["asset_id"], revision=revision, step=step))
    return resolved, missing


def _status(distance: float, interference: float, gap_mm: float) -> str:
    if interference > CONTACT_EPS_MM3:
        return "interference"
    if distance <= gap_mm:
        return "contact"
    return "clear"


def _measurement(value: Any) -> float | None:
    """Accept only a finite real measurement; bool and missing values are unknown."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def contact_graph(
    parts: list[Part],
    *,
    gap_mm: float = DEFAULT_GAP_MM,
    workdir: Path,
    runner: Callable[..., FitResult] = run_fit,
    python: str | None = None,
    timeout_s: float = 180.0,
) -> dict[str, Any]:
    """Measure every pair once and return a contact graph."""

    pairs: list[dict[str, Any]] = []
    for left in range(len(parts)):
        for right in range(left + 1, len(parts)):
            first, second = parts[left], parts[right]
            label = f"{first.asset_id}@{first.revision}__{second.asset_id}@{second.revision}"
            result = runner(
                first.step,
                second.step,
                workdir=workdir / f"{left}-{right}",
                timeout_s=timeout_s,
                python=python,
            )
            if not result.ok:
                pairs.append(
                    {
                        "a": {"asset_id": first.asset_id, "revision": first.revision},
                        "b": {"asset_id": second.asset_id, "revision": second.revision},
                        "label": label,
                        "status": "unknown",
                        "min_distance_mm": None,
                        "interference_volume_mm3": None,
                        "error": result.error,
                    }
                )
                continue
            distance = _measurement(result.payload.get("min_distance_mm"))
            interference = _measurement(result.payload.get("interference_volume_mm3"))
            if distance is None or interference is None:
                missing = []
                if distance is None:
                    missing.append("minimum distance")
                if interference is None:
                    missing.append("interference volume")
                errors = [
                    error
                    for error in (
                        result.payload.get("min_distance_error"),
                        result.payload.get("interference_error"),
                    )
                    if error
                ]
                pairs.append(
                    {
                        "a": {"asset_id": first.asset_id, "revision": first.revision},
                        "b": {"asset_id": second.asset_id, "revision": second.revision},
                        "label": label,
                        "status": "unknown",
                        "min_distance_mm": round(distance, 3) if distance is not None else None,
                        "interference_volume_mm3": round(interference, 3)
                        if interference is not None
                        else None,
                        "error": "; ".join(errors)
                        or f"measurement unavailable: {', '.join(missing)}",
                    }
                )
                continue
            pairs.append(
                {
                    "a": {"asset_id": first.asset_id, "revision": first.revision},
                    "b": {"asset_id": second.asset_id, "revision": second.revision},
                    "label": label,
                    "status": _status(distance, interference, gap_mm),
                    "min_distance_mm": round(distance, 3),
                    "interference_volume_mm3": round(interference, 3),
                }
            )
    summary = {"parts": len(parts), "pairs": len(pairs)}
    for name in ("contact", "interference", "clear", "unknown"):
        summary[name] = sum(1 for pair in pairs if pair["status"] == name)
    return {
        "gap_mm": gap_mm,
        "parts": [{"asset_id": part.asset_id, "revision": part.revision} for part in parts],
        "pairs": pairs,
        "summary": summary,
    }


def graph_digest(parts: list[Part], gap_mm: float) -> str:
    raw = json.dumps(
        {
            "parts": [[part.asset_id, part.revision, str(part.step)] for part in parts],
            "gap_mm": gap_mm,
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


__all__ = [
    "CONTACT_EPS_MM3",
    "DEFAULT_GAP_MM",
    "MAX_PARTS",
    "MIN_PARTS",
    "Part",
    "contact_graph",
    "graph_digest",
    "resolve_parts",
]
