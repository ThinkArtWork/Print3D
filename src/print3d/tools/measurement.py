"""MCP tools: feature measurement and revision diffs."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import numpy as np
from mcp.server.fastmcp import FastMCP

from .. import evaluation_report, preview, printability
from ..errors import InvalidArgument, NotFound
from ..evaluation import measure_model
from ..features import (
    DEFAULT_WALL_SAMPLES,
    DEFAULT_WALL_THRESHOLD_MM,
    _feature_fingerprint,
    measure_features,
    measure_walls,
)
from ..preview import load_stl
from ..runtime import Runtime, tool_error
from .common import load_revision, tool_payload

MEASURE_PARTS = {"summary", "walls", "holes", "gaps"}
DIFF_SAMPLES = 800
MEASURE_CACHE_SCHEMA = "measure-v2"
MEASURE_HINT = (
    "Walls are sampled ray casts; p5 is the conservative value. Holes come "
    "from STEP cylinders, else STL Z-axis sections (Z-parallel only). "
    "model_validate gives a declared tolerance gate."
)


def _stl(directory: Path, asset_id: str, revision: str) -> Path:
    path = directory / "model.stl"
    if not path.is_file():
        raise NotFound(
            f"Revision {revision} has no built model yet",
            hint=f"Call model_build with asset_id {asset_id!r} first.",
        )
    return path


def _measurement_fingerprint() -> str:
    """Hash every module that can change the cached measurement body."""

    from ..cache import content_key, file_sha256

    return content_key(
        _feature_fingerprint(),
        file_sha256(Path(__file__)),
        file_sha256(Path(evaluation_report.__file__)),
        file_sha256(Path(printability.__file__)),
        file_sha256(Path(preview.__file__)),
    )


def _measurement_payload(asset_id: str, revision: str, body: dict[str, Any]) -> dict[str, Any]:
    """Rebuild the response envelope around the cached measurement body.

    The body is content-addressed by the STL/STEP bytes and the measuring code;
    the asset id and revision belong to this request, not to the cached value.
    """

    payload = tool_payload(
        asset_id=asset_id,
        revision=revision,
        include=list(body.get("include") or []),
        summary=body.get("summary") or {},
        method=str(body.get("method") or "mesh-approx"),
    )
    for key in ("walls", "holes", "gaps"):
        if key in body:
            payload[key] = body[key]
    payload["min_feature_mm"] = body.get("min_feature_mm")
    payload["smallest_hole_mm"] = body.get("smallest_hole_mm")
    payload["hint"] = str(body.get("hint") or MEASURE_HINT)
    return payload


def _step_probe_failed(directory: Path, body: dict[str, Any]) -> bool:
    """Whether a requested STEP-derived measurement failed transiently."""

    if not (directory / "model.step").is_file():
        return False
    holes = body.get("holes")
    if isinstance(holes, dict) and (holes.get("step_error") or not holes.get("available")):
        return True
    gaps = body.get("gaps")
    return isinstance(gaps, dict) and not gaps.get("available")


def _surface_points(path: Path, count: int) -> np.ndarray:
    triangles = np.asarray(load_stl(path), dtype=np.float64).reshape(-1, 3, 3)
    if len(triangles) == 0:
        raise InvalidArgument("the mesh contains no triangles")
    edges = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    areas = np.linalg.norm(edges, axis=1) / 2.0
    weights = areas / areas.sum() if areas.sum() > 0 else None
    rng = np.random.default_rng(7)
    picks = rng.choice(len(triangles), size=min(count, len(triangles)), replace=False, p=weights)
    selected = triangles[picks]
    r1 = np.sqrt(rng.random(len(picks)))
    r2 = rng.random(len(picks))
    points = (
        (1.0 - r1)[:, None] * selected[:, 0]
        + (r1 * (1.0 - r2))[:, None] * selected[:, 1]
        + (r1 * r2)[:, None] * selected[:, 2]
    )
    return points


def _nearest(points: np.ndarray, others: np.ndarray) -> np.ndarray:
    best = np.full(len(points), np.inf)
    for start in range(0, len(points), 200):
        chunk = points[start : start + 200]
        deltas = chunk[:, None, :] - others[None, :, :]
        distances = np.sqrt(np.einsum("ijk,ijk->ij", deltas, deltas))
        best[start : start + len(chunk)] = distances.min(axis=1)
    return best


def _diff_mesh(first: Path, second: Path) -> dict[str, Any]:
    first_points = _surface_points(first, DIFF_SAMPLES)
    second_points = _surface_points(second, DIFF_SAMPLES)
    forward = _nearest(first_points, second_points)
    backward = _nearest(second_points, first_points)
    both = np.concatenate([forward, backward])
    return {
        "sampled_points": int(len(both)),
        "mean_surface_distance_mm": round(float(both.mean()), 3) + 0.0,
        "p95_surface_distance_mm": round(float(np.percentile(both, 95)), 3) + 0.0,
        "max_surface_distance_mm": round(float(both.max()), 3) + 0.0,
    }


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_measure",
        description=(
            "Read-only measurement: bbox/volume, sampled wall-thickness percentiles, holes"
            " (diameter, depth, XY, through) from STEP cylinders or STL Z-axis sections. Wall"
            " numbers are estimates, not a tolerance proof."
        ),
    )
    def model_measure(
        asset_id: str,
        revision: str = "",
        include: list[str] | None = None,
        wall_samples: int = DEFAULT_WALL_SAMPLES,
        wall_threshold_mm: float = DEFAULT_WALL_THRESHOLD_MM,
        max_gap_mm: float = 25.0,
    ) -> dict[str, Any]:
        try:
            requested = list(include or ["summary", "walls", "holes"])
            unknown = sorted(set(requested) - MEASURE_PARTS)
            if unknown:
                raise InvalidArgument(
                    f"Unknown measurement(s): {', '.join(unknown)}",
                    hint=f"Use any of: {', '.join(sorted(MEASURE_PARTS))}.",
                )
            if not requested:
                raise InvalidArgument("include must request at least one measurement")
            if max_gap_mm <= 0:
                raise InvalidArgument("max_gap_mm must be greater than zero")
            _, _, target, directory = load_revision(rt, asset_id, revision)
            stl = _stl(directory, asset_id, target)
            cache = None
            cache_key = ""
            try:
                from ..cache import content_key, file_sha256, open_cache

                cache = open_cache(rt.workspace.root, "measure", schema=MEASURE_CACHE_SCHEMA)
                step = directory / "model.step"
                cache_key = content_key(
                    file_sha256(stl),
                    file_sha256(step) if step.is_file() else "",
                    tuple(requested),
                    int(wall_samples),
                    float(wall_threshold_mm),
                    float(max_gap_mm),
                    _measurement_fingerprint(),
                    rt.loaded.config.cad.python or "",
                )
                cached = cache.get_json(cache_key)
                if (
                    isinstance(cached, dict)
                    and isinstance(cached.get("include"), list)
                    and isinstance(cached.get("summary"), dict)
                ):
                    return _measurement_payload(asset_id, target, cached)
            except (OSError, ValueError):
                cache = None
            summary = {key: value for key, value in measure_model(stl).items() if key != "method"}
            body: dict[str, Any] = {
                "include": requested,
                "summary": summary,
                "method": "mesh-approx",
            }
            if "walls" in requested:
                wall_report = measure_walls(
                    stl,
                    samples=wall_samples,
                    threshold_mm=wall_threshold_mm,
                )
                wall_report.pop("method", None)  # same value as top-level method
                body["walls"] = wall_report
            if "holes" in requested or "gaps" in requested:
                measured = measure_features(
                    directory,
                    stl,
                    cache_dir=rt.workspace.safe_path("cache/features", create_parents=True),
                    python=rt.loaded.config.cad.python or None,
                    include_walls=False,  # walls were just measured above when requested
                )
                if "holes" in requested:
                    body["holes"] = measured["holes"]
                if "gaps" in requested:
                    gaps = measured["gaps"]
                    if gaps.get("available"):
                        pairs = [
                            item for item in gaps.get("gaps", []) if item["gap_mm"] <= max_gap_mm
                        ]
                        body["gaps"] = {
                            "available": True,
                            "pairs": pairs,
                            "min_parallel_gap_mm": gaps.get("min_parallel_gap_mm"),
                            "max_gap_mm": max_gap_mm,
                        }
                    else:
                        body["gaps"] = {
                            "available": False,
                            "pairs": [],
                            "min_parallel_gap_mm": None,
                            "reason": gaps.get("reason"),
                        }

            walls = body.get("walls") or {}
            holes = body.get("holes") or {}
            gaps = body.get("gaps") or {}
            candidates = [
                walls.get("p5_wall_mm"),
                gaps.get("min_parallel_gap_mm"),
            ]
            numeric = [float(value) for value in candidates if value is not None]
            hole_diameters = [
                float(item["diameter_mm"])
                for item in (holes.get("holes") or [])
                if item.get("diameter_mm")
            ]
            body["min_feature_mm"] = round(min(numeric), 3) + 0.0 if numeric else None
            body["smallest_hole_mm"] = (
                round(min(hole_diameters), 3) + 0.0 if hole_diameters else None
            )
            body["hint"] = MEASURE_HINT
            walls_payload = body.get("walls")
            if isinstance(walls_payload, dict) and walls_payload.get("note"):
                walls_payload["note"] = (
                    "Ray-cast estimate from sampled points; openings and internal "
                    "voids can bias it. p5_wall_mm is the conservative gate; "
                    "min_wall_mm is raw, not a CAD tolerance."
                )
            if cache is not None and not _step_probe_failed(directory, body):
                with contextlib.suppress(OSError, ValueError):
                    cache.put_json(cache_key, body)
                    cache.maybe_prune()
            return _measurement_payload(asset_id, target, body)
        except (OSError, ValueError) as exc:
            return tool_error(InvalidArgument(f"Could not measure the model: {exc}"))

    @server.tool(
        name="model_diff",
        description=(
            "Read-only delta of two built revisions: bbox, volume, sampled symmetric surface"
            " distance; positive volume means material added. Not a tolerance certificate."
        ),
    )
    def model_diff(
        asset_id: str,
        from_revision: str,
        to_revision: str = "",
    ) -> dict[str, Any]:
        try:
            assets, manifest, target, to_dir = load_revision(rt, asset_id, to_revision)
            source = from_revision or (
                manifest["revisions"][-2]["revision"]
                if len(manifest.get("revisions", [])) >= 2
                else target
            )
            from_dir = assets.revision_dir(asset_id, source)
            from_stl = _stl(from_dir, asset_id, source)
            to_stl = _stl(to_dir, asset_id, target)
            first = measure_model(from_stl)
            second = measure_model(to_stl)
            bbox_delta = [
                round(float(second["bbox_mm"][i]) - float(first["bbox_mm"][i]), 3) + 0.0
                for i in range(3)
            ]
            volume_before = first.get("volume_cm3")
            volume_after = second.get("volume_cm3")
            volume_delta = (
                round(float(volume_after) - float(volume_before), 3) + 0.0
                if volume_before is not None and volume_after is not None
                else None
            )
            if source == target:
                distance = {
                    "sampled_points": 0,
                    "mean_surface_distance_mm": 0.0,
                    "p95_surface_distance_mm": 0.0,
                    "max_surface_distance_mm": 0.0,
                }
            else:
                distance = _diff_mesh(from_stl, to_stl)
            return tool_payload(
                asset_id=asset_id,
                from_revision=source,
                to_revision=target,
                bbox_mm={"from": first["bbox_mm"], "to": second["bbox_mm"]},
                bbox_delta_mm=bbox_delta,
                volume_cm3={"from": volume_before, "to": volume_after},
                volume_delta_cm3=volume_delta,
                material=(
                    "added"
                    if volume_delta is not None and volume_delta > 1e-6
                    else "removed"
                    if volume_delta is not None and volume_delta < -1e-6
                    else "unchanged"
                ),
                triangles={
                    "from": first["triangles"],
                    "to": second["triangles"],
                    "delta": second["triangles"] - first["triangles"],
                },
                **distance,
                hint=(
                    "Surface distance is sampled, not a CAD deviation. A large max "
                    "with a small mean usually means a local edit; inspect the "
                    "region before slicing."
                ),
            )
        except (OSError, ValueError) as exc:
            return tool_error(InvalidArgument(f"Could not diff the revisions: {exc}"))
