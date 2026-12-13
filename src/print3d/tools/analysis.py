"""MCP tools: analysis."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from mcp.server.fastmcp import FastMCP

from .. import printability as printability_module
from ..assets import validate_asset_id
from ..errors import InvalidArgument
from ..printability import (
    THIN_WALL_MM,
    candidate_orientations,
    evaluate_orientation,
    mesh_from_stl,
    printability_report,
)
from ..runtime import Runtime, tool_error
from .common import _bed_for_target, load_revision, tool_payload

# orientation_plan evaluates 24 candidate orientations (plus the current pose)
# per call; the table is a pure function of the mesh bytes, the bed size and the
# code that produces it, so it is worth caching whole.  ``limit`` only truncates
# the ranked table and never changes which candidates are considered.
ORIENTATION_CACHE_NAMESPACE = "orientation"
ORIENTATION_CACHE_SCHEMA = "orientation-v1"
# Canonical field order: a cache hit re-serialises every row in this order, so
# its payload is byte-identical to a freshly evaluated miss.
ORIENTATION_CURRENT_FIELDS = ("score", "fits_bed", "metrics")
ORIENTATION_ROW_FIELDS = ("score", "fits_bed", "rotation", "down_axis", "spin_deg", "metrics")
ORIENTATION_ROW_KEYS = frozenset(ORIENTATION_ROW_FIELDS)


def _valid_orientation_plan(value: Any) -> bool:
    """Whether a cached orientation table has the shape this module writes."""

    if not isinstance(value, dict):
        return False
    current = value.get("current")
    rows = value.get("rows")
    if not isinstance(current, dict) or not isinstance(rows, list):
        return False
    if not {"score", "fits_bed", "metrics"} <= current.keys():
        return False
    if len(rows) != len(candidate_orientations()):
        return False
    return all(isinstance(row, dict) and row.keys() >= ORIENTATION_ROW_KEYS for row in rows)


def _cached_orientation_plan(
    rt: Runtime, stl: Path, bed: tuple[float, float] | None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return ``(current, sorted_rows)`` for one STL, caching the full 24-row table.

    The key covers the STL content, the bed size and both code files that decide
    the verdict, so a rebuilt model, a different target or a code change miss the
    cache.  Any cache problem (unreadable cache, corrupt JSON, wrong shape, stale
    schema) is a miss: the table is recomputed and the request still succeeds.
    """

    cache = None
    cache_key = ""
    cached: Any = None
    try:
        from ..cache import content_key, file_sha256, open_cache

        cache = open_cache(
            rt.workspace.root, ORIENTATION_CACHE_NAMESPACE, schema=ORIENTATION_CACHE_SCHEMA
        )
        cache_key = content_key(
            file_sha256(stl),
            json.dumps(bed, sort_keys=True, default=str),
            file_sha256(Path(printability_module.__file__)),
            file_sha256(Path(__file__)),
        )
        cached = cache.get_json(cache_key)
    except (OSError, ValueError):
        cache = None
        cached = None
    if _valid_orientation_plan(cached):
        return (
            {field: cached["current"][field] for field in ORIENTATION_CURRENT_FIELDS},
            [{field: row[field] for field in ORIENTATION_ROW_FIELDS} for row in cached["rows"]],
        )

    triangles, normals, areas = mesh_from_stl(stl)
    evaluated_current = evaluate_orientation(triangles, normals, areas, np.eye(3), bed=bed)
    rows: list[dict[str, Any]] = []
    for down, angle, rotation in candidate_orientations():
        evaluated = evaluate_orientation(triangles, normals, areas, rotation, bed=bed)
        rows.append(
            {
                "score": evaluated["score"],
                "fits_bed": evaluated["fits_bed"],
                "rotation": evaluated["rotation"],
                "down_axis": down,
                "spin_deg": angle,
                "metrics": evaluated["metrics"],
            }
        )
    rows.sort(key=lambda item: (-item["score"], item["metrics"]["bbox_mm"][2]))
    current = {
        "score": evaluated_current["score"],
        "fits_bed": evaluated_current["fits_bed"],
        "metrics": evaluated_current["metrics"],
    }
    if cache is not None:
        with contextlib.suppress(OSError, ValueError):
            cache.put_json(cache_key, {"current": current, "rows": rows})
            cache.maybe_prune()
    return current, rows


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="printability_check",
        description=(
            "Read-only printability report: watertightness, boundary/non-manifold edges,"
            " overhang area, support volume, bed contact, thin walls, bed fit, score and"
            " issues."
        ),
    )
    def printability_check(asset_id: str, target: str = "", revision: str = "") -> dict[str, Any]:
        try:
            _, _, rev, directory = load_revision(rt, asset_id, revision, not_found=True)
            stl = directory / "model.stl"
            bed = _bed_for_target(rt, target)
            # The report is a pure function of the mesh bytes, the bed size and
            # this module's code; parsing the mesh again for the same STL is the
            # only expensive part, so cache the verdict (not the per-asset keys).
            report: dict[str, Any] | None = None
            cache = None
            cache_key = ""
            try:
                from ..cache import content_key, file_sha256, open_cache

                cache = open_cache(rt.workspace.root, "printability")
                cache_key = content_key(
                    file_sha256(stl),
                    json.dumps(bed, sort_keys=True, default=str),
                    file_sha256(Path(printability_module.__file__)),
                )
                report = cache.get_json(cache_key)
            except (OSError, ValueError):
                cache = None
            if report is None:
                triangles, normals, areas = mesh_from_stl(stl)
                report = printability_report(triangles, normals, areas, bed=bed)
                if cache is not None:
                    with contextlib.suppress(OSError, ValueError):
                        cache.put_json(cache_key, report)
                        cache.maybe_prune()
            return tool_payload(
                asset_id=asset_id,
                revision=rev,
                target=target or None,
                thin_wall_mm=THIN_WALL_MM,
                **report,
                hint=(
                    "Fix error/warning issues before slicing; if overhang dominates, "
                    "call orientation_plan."
                ),
            )
        except ValueError as exc:
            return tool_error(InvalidArgument(f"Could not inspect the mesh: {exc}"))

    @server.tool(
        name="orientation_plan",
        description=(
            "Read-only ranking of 24 build orientations by overhang area, support volume,"
            " height and bed contact."
        ),
    )
    def orientation_plan(
        asset_id: str, target: str = "", revision: str = "", limit: int = 5
    ) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            if not 1 <= int(limit) <= 24:
                raise InvalidArgument("limit must be between 1 and 24")
            _, _, rev, directory = load_revision(rt, asset_id, revision, not_found=True)
            stl = directory / "model.stl"
            bed = _bed_for_target(rt, target)
            current, rows = _cached_orientation_plan(rt, stl, bed)
            top = rows[: int(limit)]
            for index, row in enumerate(top, start=1):
                row["rank"] = index
            best = top[0]
            return tool_payload(
                asset_id=asset_id,
                revision=rev,
                target=target or None,
                bed_mm=list(bed) if bed else None,
                current={
                    "score": current["score"],
                    "fits_bed": current["fits_bed"],
                    "metrics": current["metrics"],
                },
                recommended=best,
                candidates=top,
                hint=(
                    "Rotate the part so the chosen down_axis becomes -Z (rotation is "
                    "applied as vertices @ rotation.T). Re-run printability_check after "
                    "reorienting; supports still need slicer settings."
                ),
            )
        except ValueError as exc:
            return tool_error(InvalidArgument(f"Could not inspect the mesh: {exc}"))
