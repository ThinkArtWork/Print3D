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


def _part_label(part: Part) -> str:
    return f"{part.asset_id}@{part.revision}"


def _resolve_pair_refs(ref: Any, parts: list[Part], field: str) -> list[Part]:
    if isinstance(ref, str):
        refs: list[Any] = [ref]
    elif isinstance(ref, list) and ref:
        refs = list(ref)
    else:
        raise InvalidArgument(f"{field} must be a part reference or a non-empty list of them")
    resolved: list[Part] = []
    for item in refs:
        if not isinstance(item, str) or not item:
            raise InvalidArgument(f"{field} contains a non-string reference")
        matches = [part for part in parts if item in {part.asset_id, _part_label(part)}]
        if len(matches) != 1:
            raise InvalidArgument(
                f"{field} does not name one part: {item!r}",
                hint="Use asset_id or asset_id@revision from the parts list.",
                details={"available": [_part_label(part) for part in parts]},
            )
        resolved.append(matches[0])
    return resolved


def evaluate_pairs(
    graph: dict[str, Any], parts: list[Part], specs: list[dict[str, Any]]
) -> dict[str, Any]:
    """Judge declared interface pairs against per-pair gap and overlap rules.

    The contact graph only says what the geometry does.  A pair spec says what
    the design requires: a minimum gap, or an intentional press fit.  Keep the
    two separate so an unlisted relationship is never reported as accepted.
    """

    measured: dict[tuple[str, str], dict[str, Any]] = {}
    for row in graph.get("pairs") or []:
        first = f"{row['a']['asset_id']}@{row['a']['revision']}"
        second = f"{row['b']['asset_id']}@{row['b']['revision']}"
        measured[tuple(sorted((first, second)))] = row
    rows: list[dict[str, Any]] = []
    failed: list[str] = []
    warned: list[str] = []
    for index, raw in enumerate(specs):
        if not isinstance(raw, dict):
            raise InvalidArgument(f"pairs[{index}] must be an object")
        pid = str(raw.get("id") or f"pair{index}")
        first_parts = _resolve_pair_refs(raw.get("a"), parts, f"pairs[{index}].a")
        second_parts = _resolve_pair_refs(raw.get("b"), parts, f"pairs[{index}].b")
        labels_a = [_part_label(part) for part in first_parts]
        labels_b = [_part_label(part) for part in second_parts]
        if set(labels_a) & set(labels_b):
            raise InvalidArgument(f"pairs[{index}] names the same part on both sides")
        min_gap = raw.get("min_gap_mm", 0.0)
        if isinstance(min_gap, bool) or not isinstance(min_gap, (int, float)):
            raise InvalidArgument(f"pairs[{index}].min_gap_mm must be a number")
        min_gap = float(min_gap)
        if not math.isfinite(min_gap) or min_gap < 0:
            raise InvalidArgument(f"pairs[{index}].min_gap_mm must be >= 0")
        allow_overlap = bool(raw.get("allow_overlap", False))
        required = bool(raw.get("required", True))
        combos = [
            measured.get(tuple(sorted((label_a, label_b))))
            for label_a in labels_a
            for label_b in labels_b
        ]
        gaps = [
            row.get("min_distance_mm")
            for row in combos
            if row and row.get("min_distance_mm") is not None
        ]
        overlaps = [float(row.get("interference_volume_mm3") or 0.0) for row in combos if row]
        gap = min(gaps) if gaps else None
        interference = sum(overlaps) if overlaps else None
        unknown = [row for row in combos if row is None or row.get("status") == "unknown"]
        if interference is not None and interference > CONTACT_EPS_MM3 and not allow_overlap:
            verdict = "fail"
            why = f"interference {interference:.3f} mm3 is not allowed"
        elif gap is not None and gap < min_gap:
            verdict = "fail"
            why = f"gap {gap:.3f} mm < required {min_gap:.3f} mm"
        elif unknown:
            verdict = "needs_evidence"
            why = (unknown[0] or {}).get("error") or (
                f"{len(unknown)} of {len(combos)} combinations were not measured"
            )
        elif interference is not None and interference > CONTACT_EPS_MM3:
            verdict = "pass"
            why = f"overlap {interference:.3f} mm3 is allowed"
        else:
            verdict = "pass"
            why = f"gap {gap:.3f} mm" if gap is not None else "no interference"
        if len(combos) > 1:
            why = f"{len(combos)} combinations: {why}"
        rows.append(
            {
                "id": pid,
                "a": labels_a[0] if len(labels_a) == 1 else labels_a,
                "b": labels_b[0] if len(labels_b) == 1 else labels_b,
                "min_gap_mm": min_gap,
                "allow_overlap": allow_overlap,
                "required": required,
                "gap_mm": gap,
                "interference_volume_mm3": interference,
                "verdict": verdict,
                "why": why,
            }
        )
        if verdict != "pass":
            (failed if required else warned).append(pid)
    gaps = [
        row["gap_mm"]
        for row in rows
        if row["gap_mm"] is not None
        and not (row["interference_volume_mm3"] or 0.0) > CONTACT_EPS_MM3
    ]
    if any(row["verdict"] == "fail" for row in rows if row["required"]):
        verdict = "fail"
    elif any(row["verdict"] == "needs_evidence" for row in rows if row["required"]):
        verdict = "needs_evidence"
    else:
        verdict = "pass"
    return {
        "verdict": verdict,
        "pair_count": len(rows),
        "pairs_failed": failed,
        "pairs_warned": warned,
        "min_clearance_mm": round(min(gaps), 3) if gaps else None,
        "pairs": rows,
        "honest_limits": [
            "gap is the B-rep minimum distance for the declared placement; "
            "moving a part changes it",
            "only listed pairs are accepted or rejected; unlisted relationships "
            "are measured but not judged",
        ],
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
    "evaluate_pairs",
    "graph_digest",
    "resolve_parts",
]
