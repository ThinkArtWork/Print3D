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
            triangles, normals, areas = mesh_from_stl(stl)
            current = evaluate_orientation(triangles, normals, areas, np.eye(3), bed=bed)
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
