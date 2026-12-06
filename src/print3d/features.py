"""Feature measurement: wall thickness from the mesh, holes and gaps from STEP.

``model_measure`` answers the questions a bbox cannot: how thick is the
thinnest wall, which holes exist and how big are they, and how far apart are
parallel faces.  Mesh measurements use ray casting (cheap, approximate);
STEP measurements run in a child process because they need OCCT, which the
core install deliberately does not depend on.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import processes
from .cad import clean_env, kill_group, read_result, tail
from .errors import InvalidArgument, NotFound, Print3DError
from .jobs import sha256_file
from .printability import _ray_hits, mesh_from_stl

WORKER = Path(__file__).with_name("feature_worker.py")
DEFAULT_TIMEOUT_S = 120.0
MAX_OUTPUT_CHARS = 4000
MAX_WALL_SAMPLES = 4000
DEFAULT_WALL_SAMPLES = 800
DEFAULT_WALL_THRESHOLD_MM = 1.2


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
            "note": "No ray hit the mesh twice; the model may be open or too thin to sample.",
        }
    data = np.asarray(values)
    points.sort(key=lambda item: item["thickness_mm"])
    return {
        "available": True,
        "method": "ray_cast_sampled",
        "samples": len(values),
        "threshold_mm": float(threshold_mm),
        "min_wall_mm": round(float(data.min()), 2) + 0.0,
        "p5_wall_mm": round(float(np.percentile(data, 5)), 2) + 0.0,
        "median_wall_mm": round(float(np.median(data)), 2) + 0.0,
        "thin_wall_fraction": round(float((data < threshold_mm).mean()), 3),
        "thin_points": points[:10],
        "note": (
            "Ray-cast estimate from sampled surface points; openings and internal "
            "voids can bias it. Treat min_wall_mm as a conservative p5, not a CAD tolerance."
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

    def feedback(self, *, max_output_chars: int = 2000) -> dict[str, Any]:
        data: dict[str, Any] = {
            "ok": self.ok,
            "available": self.ok,
            "holes": self.holes,
            "hole_count": len(self.holes),
            "planes": self.planes,
            "gaps": self.gaps,
            "min_parallel_gap_mm": self.min_parallel_gap_mm,
            "duration_s": round(self.duration_s, 2),
        }
        if self.error:
            data["error"] = self.error
        if self.code:
            data["error_code"] = self.code
        if not self.ok and self.hint:
            data["hint"] = self.hint
        if self.stderr.strip() and not self.ok:
            data["stderr_tail"] = tail(self.stderr, max_output_chars)
        return data


def run_step_features(
    step: str | os.PathLike[str],
    *,
    workdir: str | os.PathLike[str],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    python: str | None = None,
) -> StepFeatureResult:
    """Run :mod:`feature_worker` over a STEP file and read its JSON back."""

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
    started = time.monotonic()
    timed_out = False
    stdout = stderr = ""
    exit_code: int | None = None
    try:
        with processes.child(command, cwd=str(outdir), env=clean_env()) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_group(process)
                stdout, stderr = process.communicate()
            exit_code = process.returncode
    except OSError as exc:
        return StepFeatureResult(
            ok=False,
            error=f"could not start the feature interpreter {interpreter!r}: {exc}",
            hint="Set config.cad.python to a Python with build123d/OCP installed.",
            duration_s=time.monotonic() - started,
        )
    duration = time.monotonic() - started
    stderr = tail(stderr or "", MAX_OUTPUT_CHARS)
    payload = read_result(result_path)
    if timed_out:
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
                "Install the CAD extra (`uv pip install \"print3d[cad]\"`) or set "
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


def measure_features(
    directory: Path,
    stl: Path,
    *,
    cache_dir: Path,
    python: str | None = None,
) -> dict[str, Any]:
    """Best-effort STEP holes/gaps plus the ray-cast wall distribution."""

    holes: dict[str, Any] = {
        "available": False,
        "reason": "this revision has no model.step; rebuild it to measure holes and planar gaps",
    }
    gaps: dict[str, Any] = {"available": False, "reason": holes["reason"]}
    step = Path(directory) / "model.step"
    if step.is_file():
        token = sha256_file(step)[:12]
        workdir = Path(cache_dir) / f"{Path(directory).parent.name}_{Path(directory).name}_{token}"
        workdir.mkdir(parents=True, exist_ok=True)
        result = run_step_features(step, workdir=workdir, python=python)
        if result.ok:
            holes = {
                "available": True,
                "holes": result.holes,
                "count": len(result.holes),
                "min_parallel_gap_mm": result.min_parallel_gap_mm,
            }
            gaps = {
                "available": True,
                "gaps": result.gaps,
                "min_parallel_gap_mm": result.min_parallel_gap_mm,
            }
        else:
            holes = {"available": False, "reason": result.error or "the STEP feature probe failed"}
            gaps = {"available": False, "reason": holes["reason"]}
    try:
        walls: dict[str, Any] = measure_walls(Path(stl))
        walls["available"] = True
    except Print3DError as exc:
        walls = {"available": False, "reason": str(exc)}
    return {"holes": holes, "gaps": gaps, "walls": walls}
