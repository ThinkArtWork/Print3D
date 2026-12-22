"""Feature measurement: wall thickness from the mesh, holes and gaps from STEP.

``model_measure`` answers the questions a bbox cannot: how thick is the
thinnest wall, which holes exist and how big are they, and how far apart are
parallel faces.  Mesh measurements use ray casting (cheap, approximate);
STEP measurements run in a child process because they need OCCT, which the
core install deliberately does not depend on.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import processes
from .cache import content_key, file_sha256, open_cache
from .cad import clean_env, read_result, tail
from .errors import InvalidArgument, NotFound, Print3DError
from .jobs import sha256_file
from .printability import _ray_hits, mesh_from_stl

WORKER = Path(__file__).with_name("feature_worker.py")
DEFAULT_TIMEOUT_S = 120.0
MAX_OUTPUT_CHARS = 4000
MAX_WALL_SAMPLES = 4000
DEFAULT_WALL_SAMPLES = 800
DEFAULT_WALL_THRESHOLD_MM = 1.2


def _wall_confidence(samples: int, p5: float | None, median: float | None) -> dict[str, Any]:
    """A coarse reliability label for the sampled wall distribution."""

    if not samples or p5 is None or median is None or median <= 0:
        return {"level": "low", "samples": samples, "spread_mm": None}
    spread = max(0.0, float(median) - float(p5))
    relative = spread / float(median)
    if samples >= 400 and relative <= 0.15:
        level = "high"
    elif samples >= 150 and relative <= 0.35:
        level = "medium"
    else:
        level = "low"
    return {
        "level": level,
        "samples": samples,
        "spread_mm": round(spread, 3) + 0.0,
    }


def measure_walls(
    stl_path: str | os.PathLike[str],
    *,
    samples: int = DEFAULT_WALL_SAMPLES,
    threshold_mm: float = DEFAULT_WALL_THRESHOLD_MM,
) -> dict[str, Any]:
    """Sample triangle centroids and cast rays along the normal both ways.

    The result is a distribution, not a proof: a ray can pass through a gap or
    an opening, and a solid block reports its full thickness as a "wall".  The
    p5 value is the conservative minimum used for a gate; the raw minimum is
    reported separately and is noisier.
    """

    if not isinstance(samples, int) or isinstance(samples, bool):
        raise InvalidArgument("samples must be an integer")
    if not 50 <= samples <= MAX_WALL_SAMPLES:
        raise InvalidArgument(
            f"samples must be between 50 and {MAX_WALL_SAMPLES}",
            details={"samples": samples},
        )
    if threshold_mm <= 0:
        raise InvalidArgument("threshold_mm must be greater than zero")

    triangles, normals, areas = mesh_from_stl(stl_path)
    count = min(samples, len(triangles))
    rng = np.random.default_rng(0)
    weights = areas / areas.sum() if areas.sum() > 0 else None
    picks = rng.choice(len(triangles), size=count, replace=False, p=weights)
    origins = triangles[picks].mean(axis=1)
    values: list[float] = []
    points: list[dict[str, Any]] = []
    for index, origin in zip(picks, origins, strict=True):
        normal = normals[index]
        hits: list[float] = []
        for direction in (normal, -normal):
            hit = _ray_hits(origin + direction * 0.002, direction, triangles)
            if hit is not None:
                hits.append(hit)
        if hits:
            thickness = float(min(hits))
            values.append(thickness)
            if thickness < threshold_mm:
                points.append(
                    {
                        "point_mm": [round(float(v), 2) + 0.0 for v in origin],
                        "thickness_mm": round(thickness, 2) + 0.0,
                    }
                )
    if not values:
        return {
            "available": True,
            "method": "ray_cast_sampled",
            "samples": 0,
            "threshold_mm": float(threshold_mm),
            "min_wall_mm": None,
            "p5_wall_mm": None,
            "median_wall_mm": None,
            "thin_wall_fraction": None,
            "thin_points": [],
            "confidence": {"level": "low", "samples": 0, "spread_mm": None},
            "note": "No ray hit the mesh twice; the model may be open or too thin to sample.",
        }
    data = np.asarray(values)
    p5, median = (float(value) for value in np.percentile(data, [5, 50]))
    points.sort(key=lambda item: item["thickness_mm"])
    return {
        "available": True,
        "method": "ray_cast_sampled",
        "samples": len(values),
        "threshold_mm": float(threshold_mm),
        "min_wall_mm": round(float(data.min()), 2) + 0.0,
        "p5_wall_mm": round(p5, 2) + 0.0,
        "median_wall_mm": round(median, 2) + 0.0,
        "thin_wall_fraction": round(float((data < threshold_mm).mean()), 3),
        "thin_points": points[:10],
        "confidence": _wall_confidence(len(values), p5, median),
        "note": (
            "Ray-cast estimate from sampled surface points; openings and internal "
            "voids can bias it. Treat p5_wall_mm as the conservative gate; "
            "min_wall_mm is the raw minimum, not a CAD tolerance."
        ),
    }


def _fit_circle(points: np.ndarray) -> tuple[float, float, float, float] | None:
    """Kasa circle fit; returns (cx, cy, r, residual)."""

    if len(points) < 6:
        return None
    x = points[:, 0]
    y = points[:, 1]
    matrix = np.column_stack([x, y, np.ones_like(x)])
    target = x * x + y * y
    try:
        solution, *_ = np.linalg.lstsq(matrix, target, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx = float(solution[0] / 2.0)
    cy = float(solution[1] / 2.0)
    radius_sq = solution[2] + cx * cx + cy * cy
    if radius_sq <= 0:
        return None
    radius = float(np.sqrt(radius_sq))
    distances = np.hypot(x - cx, y - cy)
    residual = float(np.std(distances - radius))
    return cx, cy, radius, residual


def _loop_area(points: np.ndarray) -> float:
    x = points[:, 0]
    y = points[:, 1]
    return float(abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2.0)


def _point_in_polygon(x: float, y: float, points: np.ndarray) -> bool:
    inside = False
    count = len(points)
    previous = count - 1
    for current in range(count):
        xi, yi = points[current]
        xj, yj = points[previous]
        if (yi > y) != (yj > y):
            crossing = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < crossing:
                inside = not inside
        previous = current
    return inside


def _angular_coverage(points: np.ndarray, cx: float, cy: float) -> float:
    angles = np.sort(np.arctan2(points[:, 1] - cy, points[:, 0] - cx))
    gaps = np.diff(np.concatenate([angles, angles[:1] + 2.0 * np.pi]))
    return float(360.0 - np.degrees(gaps.max()))


def measure_holes_from_stl(
    stl_path: str | os.PathLike[str],
    *,
    layers: int = 7,
    max_holes: int = 64,
) -> dict[str, Any]:
    """Detect Z-axis holes from closed section loops in the mesh.

    This is the fallback when a revision has no STEP file.  A plane cuts the
    mesh at several heights; circular inner loops are fitted and grouped across
    layers.  Only holes parallel to Z are found, and pockets are reported as
    blind holes.  The result is shape evidence, not a CAD tolerance.
    """

    import trimesh

    layers = max(3, min(int(layers), 15))
    mesh = trimesh.load_mesh(str(stl_path), force="mesh")
    if mesh.is_empty:
        raise ValueError("the mesh is empty")
    bounds = np.asarray(mesh.bounds, dtype=float)
    zmin, zmax = float(bounds[0][2]), float(bounds[1][2])
    height = zmax - zmin
    if height <= 1e-6:
        return {
            "available": True,
            "holes": [],
            "count": 0,
            "method": "stl_sections",
            "note": "The part is flat; no Z-axis hole can be detected.",
        }
    z_levels = np.linspace(zmin + height * 0.15, zmax - height * 0.15, layers)
    step = height / (layers - 1)
    candidates: list[dict[str, float]] = []
    for z in z_levels:
        try:
            section = mesh.section(plane_origin=[0.0, 0.0, float(z)], plane_normal=[0.0, 0.0, 1.0])
        except ValueError:
            continue
        if section is None:
            continue
        vertices = np.asarray(section.vertices, dtype=float)
        loops: list[tuple[np.ndarray, float]] = []
        for entity in section.entities:
            indices = np.asarray(entity.points, dtype=int)
            if len(indices) < 6:
                continue
            points = vertices[indices][:, :2]
            if np.linalg.norm(points[0] - points[-1]) > 1e-4:
                continue
            loops.append((points, _loop_area(points)))
        for index, (points, area) in enumerate(loops):
            fitted = _fit_circle(points)
            if fitted is None:
                continue
            cx, cy, radius, residual = fitted
            if radius < 0.4:
                continue
            if residual > max(0.04, 0.03 * radius):
                continue
            if _angular_coverage(points, cx, cy) < 300.0:
                continue
            enclosed = sum(
                1
                for other_index, (other, other_area) in enumerate(loops)
                if other_index != index
                and other_area > area * 1.2
                and _point_in_polygon(cx, cy, other)
            )
            if enclosed < 1:
                continue
            candidates.append({"x": cx, "y": cy, "r": radius, "z": float(z)})

    groups: list[dict[str, Any]] = []
    for candidate in candidates:
        for group in groups:
            if (
                abs(candidate["x"] - group["x"]) <= 0.35
                and abs(candidate["y"] - group["y"]) <= 0.35
                and abs(candidate["r"] - group["r"]) <= 0.08
            ):
                group["zs"].append(candidate["z"])
                group["x"] = float(np.mean([group["x"], candidate["x"]]))
                group["y"] = float(np.mean([group["y"], candidate["y"]]))
                break
        else:
            groups.append(
                {
                    "x": candidate["x"],
                    "y": candidate["y"],
                    "r": candidate["r"],
                    "zs": [candidate["z"]],
                }
            )

    holes: list[dict[str, Any]] = []
    for group in groups:
        zs = sorted(group["zs"])
        if len(zs) < 2:
            continue
        through = zs[0] <= zmin + height * 0.2 and zs[-1] >= zmax - height * 0.2
        depth = height if through else min(height, (zs[-1] - zs[0]) + step)
        centre_z = (zs[0] + zs[-1]) / 2.0
        holes.append(
            {
                "diameter_mm": round(group["r"] * 2.0, 3) + 0.0,
                "radius_mm": round(group["r"], 3) + 0.0,
                "depth_mm": round(depth, 3) + 0.0,
                "through_estimate": bool(through),
                "axis": [0.0, 0.0, 1.0],
                "origin_mm": [round(group["x"], 3), round(group["y"], 3), round(centre_z, 3)],
                "position_mm": [round(group["x"], 3), round(group["y"], 3)],
                "center_mm": [round(group["x"], 3), round(group["y"], 3), round(centre_z, 3)],
                "method": "stl_sections",
            }
        )
    holes.sort(key=lambda item: (-float(item["depth_mm"]), float(item["diameter_mm"])))
    holes = holes[:max_holes]
    return {
        "available": True,
        "holes": holes,
        "count": len(holes),
        "method": "stl_sections",
        "note": (
            "Fallback from Z-axis section loops; only holes parallel to Z are "
            "detected and cylindrical pockets read as blind holes."
        ),
    }


@dataclass(slots=True)
class StepFeatureResult:
    ok: bool
    holes: list[dict[str, Any]] = field(default_factory=list)
    planes: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    min_parallel_gap_mm: float | None = None
    duration_s: float = 0.0
    error: str | None = None
    code: str | None = None
    hint: str | None = None
    stderr: str = ""


def run_step_features(
    step: str | os.PathLike[str],
    *,
    workdir: str | os.PathLike[str],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    python: str | None = None,
    warm: bool | None = None,
) -> StepFeatureResult:
    """Run :mod:`feature_worker` over a STEP file and read its JSON back.

    ``warm`` mirrors :func:`print3d.cad.run_script`: the default uses the
    preloaded zygote in :mod:`print3d.warm_pool` when the platform supports it
    and falls back to a cold interpreter otherwise.
    """

    step_path = Path(step).expanduser().resolve()
    if not step_path.is_file():
        raise NotFound(
            f"STEP file not found: {step}",
            hint="Build the revision first; feature measurement reads model.step.",
        )
    outdir = Path(workdir).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    result_path = outdir / "features.json"
    result_path.unlink(missing_ok=True)

    interpreter = python or sys.executable
    command = [
        interpreter,
        "-I",
        "-B",
        str(WORKER),
        str(step_path),
        str(result_path),
    ]
    bounded: processes.Bounded | None = None
    if warm is not False:
        from . import warm_pool

        bounded = warm_pool.run_warm(command, cwd=outdir, timeout=timeout_s, python=interpreter)
    if bounded is None:
        bounded = processes.run_bounded(
            command, cwd=str(outdir), env=clean_env(), timeout=timeout_s
        )
    if bounded.start_error is not None:
        return StepFeatureResult(
            ok=False,
            error=(
                f"could not start the feature interpreter {interpreter!r}: {bounded.start_error}"
            ),
            hint="Set config.cad.python to a Python with build123d/OCP installed.",
            duration_s=bounded.duration_s,
        )
    duration = bounded.duration_s
    exit_code = bounded.exit_code
    stderr = tail(bounded.stderr, MAX_OUTPUT_CHARS)
    payload = read_result(result_path)
    if bounded.timed_out:
        return StepFeatureResult(
            ok=False,
            duration_s=duration,
            error=f"STEP feature measurement exceeded the {timeout_s:.0f}s budget",
            hint="Simplify the model or raise the timeout.",
            stderr=stderr,
        )
    if payload is None:
        return StepFeatureResult(
            ok=False,
            duration_s=duration,
            error=f"the feature interpreter exited without a result (code {exit_code})",
            hint=(
                'Install the CAD extra (`uv pip install "print3d[cad]"`) or set '
                "config.cad.python, then rerun `print3d doctor`."
            ),
            stderr=stderr,
        )
    holes = [item for item in payload.get("holes", []) if isinstance(item, dict)]
    planes = [item for item in payload.get("planes", []) if isinstance(item, dict)]
    gaps = [item for item in payload.get("gaps", []) if isinstance(item, dict)]
    gap = payload.get("min_parallel_gap_mm")
    return StepFeatureResult(
        ok=bool(payload.get("ok")),
        holes=holes,
        planes=planes,
        gaps=gaps,
        min_parallel_gap_mm=float(gap) if isinstance(gap, (int, float)) else None,
        duration_s=duration,
        error=payload.get("error"),
        code=payload.get("code"),
        hint=payload.get("hint"),
        stderr=stderr,
    )


def prefetch(python: str | None = None) -> None:
    """Warm the STEP feature interpreter in the background so the first probe is fast."""

    from . import warm_pool

    warm_pool.prefetch(python or sys.executable, WORKER)


def _feature_fingerprint() -> str:
    """Content hash of the measuring code, so a code edit invalidates cached results."""

    from . import mesh, preview, printability

    return content_key(
        file_sha256(Path(__file__)),
        file_sha256(WORKER),
        file_sha256(Path(printability.__file__)),
        file_sha256(Path(preview.__file__)),
        file_sha256(Path(mesh.__file__)),
    )


def measure_features(
    directory: Path,
    stl: Path,
    *,
    cache_dir: Path,
    python: str | None = None,
    include_walls: bool = True,
) -> dict[str, Any]:
    """Best-effort STEP holes/gaps plus the ray-cast wall distribution.

    The result is a pure function of the STEP bytes, the STL bytes, the measuring
    code and the CAD interpreter, but the STEP half pays a full OCP import per
    call (~1 s).  Successful results are therefore cached by content hash; a
    failed probe is never cached so a transient error is retried normally.

    ``include_walls=False`` skips the ray-cast wall scan for callers that already
    measured walls; the key includes the flag so both variants cache separately.
    """

    step = Path(directory) / "model.step"
    stl_path = Path(stl)
    cache = open_cache(Path(cache_dir).parent.parent, "features")
    key = content_key(
        sha256_file(step) if step.is_file() else "",
        sha256_file(stl_path) if stl_path.is_file() else "",
        _feature_fingerprint(),
        python or "",
        include_walls,
    )
    cached = cache.get_json(key)
    if cached is not None:
        return cached

    missing_step_holes = "this revision has no model.step; holes fall back to STL sections"
    missing_step_gaps = "this revision has no model.step; planar gaps need STEP"
    holes: dict[str, Any] = {"available": False, "reason": missing_step_holes}
    gaps: dict[str, Any] = {"available": False, "reason": missing_step_gaps}
    step_error = ""
    if step.is_file():
        token = sha256_file(step)[:12]
        workdir = Path(cache_dir) / f"{Path(directory).parent.name}_{Path(directory).name}_{token}"
        workdir.mkdir(parents=True, exist_ok=True)
        try:
            result = run_step_features(step, workdir=workdir, python=python)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if result.ok:
            holes = {
                "available": True,
                "holes": result.holes,
                "count": len(result.holes),
                "min_parallel_gap_mm": result.min_parallel_gap_mm,
                "method": "step_cylinders",
            }
            gaps = {
                "available": True,
                "gaps": result.gaps,
                "min_parallel_gap_mm": result.min_parallel_gap_mm,
            }
        else:
            step_error = result.error or "the STEP feature probe failed"
            gaps = {"available": False, "reason": step_error}
    if not holes.get("available"):
        try:
            fallback = measure_holes_from_stl(stl)
            fallback["source"] = "stl_fallback"
            if step_error:
                fallback["step_error"] = step_error
            holes = fallback
        except (Print3DError, ValueError, OSError) as exc:
            holes["reason"] = (
                f"{holes.get('reason', 'hole measurement unavailable')}; STL fallback failed: {exc}"
            )
    measured: dict[str, Any] = {"holes": holes, "gaps": gaps}
    if include_walls:
        try:
            walls: dict[str, Any] = measure_walls(Path(stl))
            walls["available"] = True
        except Print3DError as exc:
            walls = {"available": False, "reason": str(exc)}
        measured["walls"] = walls
    # A STEP probe failure is transient; caching it would hide recovery for the
    # whole freshness window.  Cache writes are best-effort and must never turn
    # a completed measurement into a tool error.
    walls_ok = not include_walls or bool(measured["walls"].get("available"))
    if holes.get("available") and walls_ok and not step_error:
        with contextlib.suppress(OSError, ValueError):
            cache.put_json(key, measured)
            cache.maybe_prune()
    return measured
