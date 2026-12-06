"""MCP tools: feature measurement and revision diffs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from mcp.server.fastmcp import FastMCP

from ..assets import AssetStore, validate_asset_id
from ..errors import InvalidArgument, NotFound, Print3DError
from ..evaluation import measure_model
from ..features import (
    DEFAULT_WALL_SAMPLES,
    DEFAULT_WALL_THRESHOLD_MM,
    measure_walls,
    run_step_features,
)
from ..jobs import sha256_file
from ..preview import load_stl
from ..runtime import Runtime, tool_error

MEASURE_PARTS = {"summary", "walls", "holes", "gaps"}
DIFF_SAMPLES = 800


def _revision(
    assets: AssetStore, asset_id: str, revision: str
) -> tuple[dict[str, Any], str, Path]:
    manifest = assets.load(asset_id)
    target = revision or assets.latest_revision(manifest)
    if not target:
        raise InvalidArgument(
            f"Asset {asset_id} has no revisions",
            hint="Call model_write first.",
        )
    return manifest, target, assets.revision_dir(asset_id, target)


def _stl(directory: Path, asset_id: str, revision: str) -> Path:
    path = directory / "model.stl"
    if not path.is_file():
        raise NotFound(
            f"Revision {revision} has no built model yet",
            hint=f"Call model_build with asset_id {asset_id!r} first.",
        )
    return path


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
            "Read-only feature measurement for a built revision. Returns STL bbox/"
            "volume plus sampled wall-thickness percentiles and, when model.step "
            "exists, cylindrical holes (diameter, depth, axis, through estimate) and "
            "parallel planar gaps from STEP. Wall numbers are ray-cast estimates with "
            "explicit sampling; holes need the CAD extra. Nothing here proves a "
            "tolerance — use model_validate for a declared gate."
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
            validate_asset_id(asset_id)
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
            assets = AssetStore(rt.workspace)
            manifest, target, directory = _revision(assets, asset_id, revision)
            stl = _stl(directory, asset_id, target)
            summary = measure_model(stl)
            payload: dict[str, Any] = {
                "ok": True,
                "writes_performed": False,
                "asset_id": asset_id,
                "revision": target,
                "include": requested,
                "summary": summary,
            }
            if "walls" in requested:
                payload["walls"] = measure_walls(
                    stl,
                    samples=wall_samples,
                    threshold_mm=wall_threshold_mm,
                )
            step = directory / "model.step"
            if "holes" in requested or "gaps" in requested:
                if step.is_file():
                    cache = rt.workspace.safe_path(
                        "cache/features/"
                        f"{asset_id}_{target}_{sha256_file(step)[:12]}",
                        create_parents=True,
                    )
                    result = run_step_features(
                        step,
                        workdir=cache,
                        timeout_s=120.0,
                        python=rt.loaded.config.cad.python or None,
                    )
                    if "holes" in requested:
                        payload["holes"] = {
                            "available": result.ok,
                            "holes": result.holes,
                            "count": len(result.holes),
                            "methods": "STEP cylindrical faces",
                            **(
                                {}
                                if result.ok
                                else {
                                    "reason": result.error,
                                    "error_code": result.code,
                                    "hint": result.hint,
                                }
                            ),
                        }
                    if "gaps" in requested:
                        payload["gaps"] = {
                            "available": result.ok,
                            "pairs": [
                                item for item in result.gaps if item["gap_mm"] <= max_gap_mm
                            ],
                            "min_parallel_gap_mm": result.min_parallel_gap_mm,
                            "max_gap_mm": max_gap_mm,
                        }
                else:
                    reason = (
                        "revision has no model.step (Blender, imported mesh or CAD extra "
                        "build); holes and planar gaps need a B-rep STEP"
                    )
                    if "holes" in requested:
                        payload["holes"] = {
                            "available": False,
                            "holes": [],
                            "count": 0,
                            "reason": reason,
                        }
                    if "gaps" in requested:
                        payload["gaps"] = {
                            "available": False,
                            "pairs": [],
                            "min_parallel_gap_mm": None,
                            "reason": reason,
                        }

            walls = payload.get("walls") or {}
            holes = payload.get("holes") or {}
            gaps = payload.get("gaps") or {}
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
            payload["min_feature_mm"] = round(min(numeric), 3) + 0.0 if numeric else None
            payload["smallest_hole_mm"] = (
                round(min(hole_diameters), 3) + 0.0 if hole_diameters else None
            )
            payload["hint"] = (
                "Walls are sampled ray casts (p5 is the conservative value); holes "
                "are STEP cylindrical faces and outer cylinders are excluded. Use "
                "model_validate for a declared tolerance gate."
            )
            return payload
        except Print3DError as exc:
            return tool_error(exc)
        except (OSError, ValueError) as exc:
            return tool_error(InvalidArgument(f"Could not measure the model: {exc}"))

    @server.tool(
        name="model_diff",
        description=(
            "Read-only comparison of two built revisions of one asset: bbox and "
            "volume deltas plus a sampled symmetric surface distance. Positive "
            "volume means material was added. Use it to review an edit before "
            "re-slicing; it is not a tolerance certificate."
        ),
    )
    def model_diff(
        asset_id: str,
        from_revision: str,
        to_revision: str = "",
    ) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            assets = AssetStore(rt.workspace)
            manifest, target, to_dir = _revision(assets, asset_id, to_revision)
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
                round(float(second["bbox_mm"][index]) - float(first["bbox_mm"][index]), 3)
                + 0.0
                for index in range(3)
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
            return {
                "ok": True,
                "writes_performed": False,
                "asset_id": asset_id,
                "from_revision": source,
                "to_revision": target,
                "bbox_mm": {"from": first["bbox_mm"], "to": second["bbox_mm"]},
                "bbox_delta_mm": bbox_delta,
                "volume_cm3": {"from": volume_before, "to": volume_after},
                "volume_delta_cm3": volume_delta,
                "material": (
                    "added"
                    if volume_delta is not None and volume_delta > 1e-6
                    else "removed"
                    if volume_delta is not None and volume_delta < -1e-6
                    else "unchanged"
                ),
                "triangles": {
                    "from": first["triangles"],
                    "to": second["triangles"],
                    "delta": second["triangles"] - first["triangles"],
                },
                **distance,
                "hint": (
                    "Surface distance is sampled, not a CAD deviation. A large max "
                    "with a small mean usually means a local edit; inspect the "
                    "region before slicing."
                ),
            }
        except Print3DError as exc:
            return tool_error(exc)
        except (OSError, ValueError) as exc:
            return tool_error(InvalidArgument(f"Could not diff the revisions: {exc}"))
