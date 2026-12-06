"""One build's evidence: geometry, declared dimensions, printability.

Every mesh-producing path (``blender_run``, ``mesh_fit``, cloud generation)
ends with an STL and the same three questions: is it watertight, does it match
what was asked for, and would it print.  Answering them in one module keeps the
tools honest (no tool invents its own "ok") and lets a client compare a Blender
mesh with a build123d part on the same scale.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .evaluation import measure_model, normalise_spec, validation_report
from .mesh import stats_for_stl
from .printability import THIN_WALL_MM, mesh_from_stl, printability_report

_ORDER = {"pass": 0, "warn": 1, "needs_evidence": 1, "fail": 2}


def geometry_verdict(checks: dict[str, Any]) -> str:
    """pass / warn / fail from the STL checks alone."""

    if not checks.get("triangles") or not checks.get("watertight"):
        return "fail"
    if checks.get("is_valid") is False:
        # The STEP/B-rep kernel rejected the solid even though the tessellation
        # closed.  That is a warning, not a pass: downstream tools see a mesh,
        # but the model is not a valid solid.
        return "warn"
    if checks.get("nonmanifold_edges") or checks.get("degenerate_triangles"):
        return "warn"
    return "pass"


def spec_verdict(stl: str | Path, spec: dict[str, Any] | None) -> dict[str, Any] | None:
    """Dimension and feature verdict for a declared spec, or ``None``."""

    if not spec:
        return None
    resolved = normalise_spec(spec)
    report = validation_report(
        resolved,
        measure_model(stl),
        actual_source=Path(stl).name,
    )
    return {
        "profile": resolved["profile"],
        "status": report["status"],
        "blocking": report["blocking"],
        "dimensions": report["summary"],
        "features": report["features_summary"],
        "failed": [
            row["id"]
            for row in report["dimensions"]
            if row["status"] in {"fail", "needs_evidence"}
        ][:5],
        "remaining_evidence": report["remaining_evidence"],
    }


def printability_verdict(
    stl: str | Path,
    *,
    bed: tuple[float, float] | None = None,
    thin_wall_mm: float = THIN_WALL_MM,
) -> dict[str, Any]:
    """Printability score and the issue codes that drive it."""

    triangles, normals, areas = mesh_from_stl(stl)
    report = printability_report(
        triangles,
        normals,
        areas,
        bed=bed,
        thin_wall_mm=thin_wall_mm,
    )
    issues = report["issues"]
    if any(item["severity"] == "error" for item in issues):
        verdict = "fail"
    elif issues:
        verdict = "warn"
    else:
        verdict = "pass"
    return {
        "verdict": verdict,
        "score": report["score"],
        "thin_wall_mm": thin_wall_mm,
        "issues": [item["code"] for item in issues][:6],
    }


def evidence(
    stl: str | Path,
    *,
    checks: dict[str, Any] | None = None,
    spec: dict[str, Any] | None = None,
    bed: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Compact evidence package for one built STL.

    ``checks`` is the caller's existing STL summary when it has one; otherwise
    the file is inspected here.  The overall verdict is the worst part, so a
    watertight mesh with a missed required dimension still reads as ``fail``.
    """

    checks = checks or stats_for_stl(stl)
    geometry = geometry_verdict(checks)
    declared = spec_verdict(stl, spec)
    printable = printability_verdict(stl, bed=bed)
    statuses = [geometry, printable["verdict"]]
    if declared:
        statuses.append(declared["status"])
    verdict = max(statuses, key=lambda item: _ORDER.get(item, 2))
    pkg: dict[str, Any] = {
        "verdict": verdict,
        "geometry": {
            "triangles": checks.get("triangles"),
            "watertight": checks.get("watertight"),
            "boundary_edges": checks.get("boundary_edges"),
            "nonmanifold_edges": checks.get("nonmanifold_edges"),
            "degenerate_triangles": checks.get("degenerate_triangles"),
            "is_valid": checks.get("is_valid"),
            "bbox_mm": checks.get("bbox_mm"),
            "volume_cm3": checks.get("volume_cm3"),
        },
        "printability": printable,
    }
    if declared is not None:
        pkg["spec"] = declared
    return pkg


def size_spec(exact: list[float] | None, uniform_mm: float = 0.0) -> dict | None:
    """Turn a requested fit size into a normalised spec for the accuracy gate."""
    dimensions: list[dict] = []
    if exact:
        for axis, value in zip(("x", "y", "z"), exact, strict=False):
            dimensions.append(
                {
                    "id": axis,
                    "measure": f"bbox_{axis}",
                    "nominal_mm": float(value),
                    "tolerance_mm": 0.5,
                    "source": "user",
                }
            )
    elif uniform_mm:
        dimensions.append(
            {
                "id": "max",
                "measure": "bbox_max",
                "nominal_mm": float(uniform_mm),
                "tolerance_mm": 0.5,
                "source": "user",
            }
        )
    if not dimensions:
        return None
    return normalise_spec({"profile": "parametric_part", "dimensions": dimensions})
