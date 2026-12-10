"""model_fit: measure clearance and interference between two revisions."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import AssetStore
from ..errors import InvalidArgument
from ..fit import run_fit
from ..runtime import Runtime
from .common import resolve_revision

CHECK_TYPES = {"clearance", "interference", "hole_shaft"}
DEFAULT_CHECKS: list[dict[str, Any]] = [
    {"type": "clearance", "nominal_mm": 0.0, "tolerance_mm": 0.1},
    {"type": "interference"},
]


def _number(check: dict[str, Any], key: str, default: float, *, minimum: float = 0.0) -> float:
    value = check.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidArgument(f"check {check.get('id', '?')}: {key} must be a number")
    value = float(value)
    if not math.isfinite(value) or value < minimum:
        raise InvalidArgument(f"check {check.get('id', '?')}: {key} must be >= {minimum:g}")
    return value


def _parse_checks(checks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if checks is None:
        checks = [dict(item) for item in DEFAULT_CHECKS]
    if not isinstance(checks, list) or not checks:
        raise InvalidArgument(
            "checks must be a non-empty list", hint="Omit checks to use clearance + interference."
        )
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(checks):
        if not isinstance(raw, dict):
            raise InvalidArgument(f"check {index + 1} must be an object")
        kind = str(raw.get("type", "")).strip().lower()
        if kind not in CHECK_TYPES:
            raise InvalidArgument(
                f"unknown fit check type {kind!r}",
                hint="Use clearance, interference or hole_shaft.",
            )
        check_id = str(raw.get("id") or f"check-{index + 1}")
        if check_id in seen:
            raise InvalidArgument(f"duplicate fit check id {check_id!r}")
        seen.add(check_id)
        item: dict[str, Any] = {
            "id": check_id,
            "type": kind,
            "required": bool(raw.get("required", True)),
        }
        if kind == "clearance":
            item["nominal_mm"] = _number(raw, "nominal_mm", 0.0)
            item["tolerance_mm"] = _number(raw, "tolerance_mm", 0.1)
        elif kind == "hole_shaft":
            item["nominal_clearance_mm"] = _number(raw, "nominal_clearance_mm", 0.2)
            item["tolerance_mm"] = _number(raw, "tolerance_mm", 0.1)
            item["max_offset_mm"] = _number(raw, "max_offset_mm", 0.5)
        else:
            item["max_volume_mm3"] = _number(raw, "max_volume_mm3", 1.0)
        parsed.append(item)
    return parsed


def _revision(store: AssetStore, asset_id: str, revision: str) -> tuple[str, Path]:
    _, chosen, directory = resolve_revision(
        store,
        asset_id,
        revision,
        no_revisions_message=f"asset {asset_id!r} has no built revision",
        no_revisions_hint="Call model_build first.",
    )
    return chosen, directory


def _check(
    spec: dict[str, Any],
    *,
    status: str,
    measured: Any,
    expected: Any,
    detail: str,
) -> dict[str, Any]:
    return {
        "id": spec["id"],
        "type": spec["type"],
        "status": status,
        "blocking": status == "fail" and bool(spec.get("required", True)),
        "measured": measured,
        "expected": expected,
        "detail": detail,
    }


def _measurement(payload: dict[str, Any], key: str) -> float | None:
    """Return a finite measured value, or None when the worker could not measure it.

    A real measurement may be ``0.0``; only ``None`` means unknown, so callers
    must not turn a missing value into zero.
    """
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _measurement_error(payload: dict[str, Any], key: str) -> str:
    error = payload.get(f"{key.removesuffix('_mm3').removesuffix('_mm')}_error")
    return f" ({error})" if error else ""


def _evaluate(spec: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    kind = spec["type"]
    if kind == "clearance":
        measured = _measurement(payload, "min_distance_mm")
        if measured is None:
            return _check(
                spec,
                status="needs_evidence",
                measured=None,
                expected=spec,
                detail="minimum distance is unavailable"
                + _measurement_error(payload, "min_distance_mm"),
            )
        nominal = float(spec["nominal_mm"])
        tolerance = float(spec["tolerance_mm"])
        if measured < nominal - tolerance:
            status = "fail"
        elif measured < nominal:
            status = "warn"
        else:
            status = "pass"
        return _check(
            spec,
            status=status,
            measured=round(measured, 3),
            expected={"nominal_mm": nominal, "tolerance_mm": tolerance},
            detail=f"closest surface distance {measured:.3f} mm (nominal {nominal:g} ± {tolerance:g})",
        )

    if kind == "interference":
        measured = _measurement(payload, "interference_volume_mm3")
        if measured is None:
            return _check(
                spec,
                status="needs_evidence",
                measured=None,
                expected=spec,
                detail="interference volume is unavailable"
                + _measurement_error(payload, "interference_volume_mm3"),
            )
        limit = float(spec["max_volume_mm3"])
        if measured > limit:
            status = "fail"
        elif measured > 0:
            status = "warn"
        else:
            status = "pass"
        return _check(
            spec,
            status=status,
            measured=round(measured, 3),
            expected={"max_volume_mm3": limit},
            detail=f"common volume {measured:.3f} mm3 (limit {limit:g})",
        )

    pairs = payload.get("pairs") or []
    if not pairs:
        return _check(
            spec,
            status="needs_evidence",
            measured=None,
            expected=spec,
            detail="no parallel hole/shaft pair was found; place both parts in the same assembly frame",
        )
    pair = min(
        pairs, key=lambda item: (item.get("axis_offset_mm", 0.0), -item.get("clearance_mm", 0.0))
    )
    try:
        clearance = float(pair["clearance_mm"])
        offset = float(pair["axis_offset_mm"])
    except (KeyError, TypeError, ValueError):
        clearance = offset = float("nan")
    if not math.isfinite(clearance) or not math.isfinite(offset):
        return _check(
            spec,
            status="needs_evidence",
            measured=None,
            expected=spec,
            detail="hole/shaft clearance is unavailable",
        )
    nominal = float(spec["nominal_clearance_mm"])
    tolerance = float(spec["tolerance_mm"])
    max_offset = float(spec["max_offset_mm"])
    if clearance < nominal - tolerance or offset > max_offset:
        status = "fail"
    elif clearance < nominal:
        status = "warn"
    else:
        status = "pass"
    return _check(
        spec,
        status=status,
        measured={
            "clearance_mm": round(clearance, 3),
            "axis_offset_mm": round(offset, 3),
            "hole_diameter_mm": pair.get("hole_diameter_mm"),
            "shaft_diameter_mm": pair.get("shaft_diameter_mm"),
        },
        expected={
            "nominal_clearance_mm": nominal,
            "tolerance_mm": tolerance,
            "max_offset_mm": max_offset,
        },
        detail=(
            f"hole {pair.get('hole_diameter_mm')} mm / shaft {pair.get('shaft_diameter_mm')} mm: "
            f"clearance {clearance:.3f} mm, axis offset {offset:.3f} mm"
        ),
    )


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_fit",
        description=(
            "Measure fit between two built revisions that share one coordinate frame: "
            "minimum surface distance, interference volume, and parallel hole/shaft "
            "clearance with axis offset. Checks are advisory evidence for functional "
            "parts; this is not an assembly kinematics or tolerance certificate."
        ),
    )
    def model_fit(
        asset_a: str,
        asset_b: str,
        checks: list[dict[str, Any]] | None = None,
        revision_a: str = "",
        revision_b: str = "",
        timeout_s: float = 180.0,
    ) -> dict[str, Any]:
        specs = _parse_checks(checks)
        store = AssetStore(rt.workspace)
        rev_a, dir_a = _revision(store, asset_a, revision_a)
        rev_b, dir_b = _revision(store, asset_b, revision_b)
        step_a = dir_a / "model.step"
        step_b = dir_b / "model.step"
        missing = [f"{asset_a}@{rev_a}" for path in (step_a,) if not path.is_file()]
        missing += [f"{asset_b}@{rev_b}" for path in (step_b,) if not path.is_file()]
        if missing:
            results = [
                _check(
                    spec,
                    status="needs_evidence",
                    measured=None,
                    expected=spec,
                    detail="model.step is missing; fit needs B-rep geometry",
                )
                for spec in specs
            ]
            return {
                "ok": True,
                "writes_performed": False,
                "status": "needs_evidence",
                "blocking": False,
                "assets": {
                    "a": {"asset_id": asset_a, "revision": rev_a},
                    "b": {"asset_id": asset_b, "revision": rev_b},
                },
                "checks": results,
                "summary": {"pass": 0, "warn": 0, "fail": 0, "needs_evidence": len(results)},
                "hint": "Export STEP from model_build; STL-only revisions cannot be fitted.",
            }
        workdir = rt.workspace.root / "cache" / "fit" / f"{asset_a}_{rev_a}__{asset_b}_{rev_b}"
        result = run_fit(
            step_a,
            step_b,
            workdir=workdir,
            timeout_s=max(1.0, float(timeout_s)),
            python=getattr(rt.loaded.config.cad, "python", None),
        )
        if not result.ok:
            return {
                "ok": False,
                "writes_performed": False,
                "error": result.error or "fit measurement failed",
                "hint": result.hint,
                "error_code": result.payload.get("code") if result.payload else None,
                "assets": {
                    "a": {"asset_id": asset_a, "revision": rev_a},
                    "b": {"asset_id": asset_b, "revision": rev_b},
                },
            }
        payload = result.payload
        results = [_evaluate(spec, payload) for spec in specs]
        summary = {
            status: sum(1 for item in results if item["status"] == status)
            for status in ("pass", "warn", "fail", "needs_evidence")
        }
        if summary["fail"]:
            status = "fail"
        elif summary["needs_evidence"]:
            status = "needs_evidence"
        elif summary["warn"]:
            status = "warn"
        else:
            status = "pass"
        return {
            "ok": True,
            "writes_performed": False,
            "status": status,
            "blocking": any(item["blocking"] for item in results),
            "assets": {
                "a": {"asset_id": asset_a, "revision": rev_a},
                "b": {"asset_id": asset_b, "revision": rev_b},
            },
            "checks": results,
            "summary": summary,
            "measurements_complete": payload.get("complete"),
            "measurements": {
                "min_distance_mm": payload.get("min_distance_mm"),
                "interference_volume_mm3": payload.get("interference_volume_mm3"),
                "hole_shaft_pairs": payload.get("pairs", [])[:10],
                "holes": payload.get("holes", [])[:20],
                "shafts": payload.get("shafts", [])[:20],
            },
            "bbox_a_mm": payload.get("bbox_a_mm"),
            "bbox_b_mm": payload.get("bbox_b_mm"),
            "duration_s": round(result.duration_s, 3),
            "hint": (
                "Positions are in the authored STEP coordinates; place both parts in "
                "one assembly frame before fitting. Use hole_shaft for clearance/offset, "
                "interference for overlap and clearance for closest approach."
            ),
        }


__all__ = ["register", "CHECK_TYPES"]
