"""MCP tools: 3MF mesh inspection, comparison, hole resizing and repair.

The 3MF reader/editor is a port of the CLI-Anything 3MF harness (see NOTICE).
Edits are file based: ``source`` and ``out_path`` are workspace-relative
``.3mf`` paths.  Writing tools never overwrite their source in place.
"""

from __future__ import annotations

import hashlib
import math
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from mcp.server.fastmcp import FastMCP

from ..errors import InvalidArgument
from ..runtime import Runtime
from ..threemf import (
    InspectParams,
    compare_meshes,
    get_mesh_info,
    inspect_mesh,
    parse_3mf,
    repair_mesh,
    resize_holes,
    write_3mf,
)
from ..threemf import fix_normals as fix_mesh_normals
from .common import confirm_or_raise, tool_errors, tool_payload

_LIMITS_INSPECT = [
    "Hole detection is a cross-section circle-fit heuristic, not semantic B-rep; check hole_id, chord and confidence before editing.",
    "Component-instance transforms and build-item placement are preserved but not interpreted; only mesh objects are edited.",
    "Units are the file's declared model unit (normally millimeter); the 3MF reader does not rescale.",
]
_LIMITS_EDIT = [
    "Only mesh geometry changes; metadata, slicer settings, thumbnails and triangle attributes are preserved as parsed.",
    "Verify the output with mesh_inspect or model_measure; a repaired or resized mesh is not guaranteed watertight.",
    "The source file is never overwritten; pass a new out_path.",
]
_LIMITS_COMPARE = [
    "Compares vertex/face counts, volume and watertight flags, not surface distance or shape similarity.",
    "Meshes are paired by object order (mesh_index); identical order is not a guarantee of matching parts.",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(rt: Runtime, source: str) -> tuple[Path, Any]:
    """Resolve, check and parse one workspace ``.3mf`` file."""
    path = rt.workspace.safe_path(source, must_exist=True)
    if path.suffix.lower() != ".3mf":
        raise InvalidArgument(
            f"source must be a .3mf file: {source!r}",
            hint="Pass a workspace-relative path ending in .3mf (e.g. uploads/part.3mf).",
        )
    try:
        data = parse_3mf(str(path))
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, OSError, ValueError) as exc:
        raise InvalidArgument(
            f"Cannot parse 3MF file {source!r}: {exc}",
            hint="Check that the file is a valid 3MF zip with a 3D model XML part and mesh objects.",
        ) from exc
    if not data.meshes:
        raise InvalidArgument(
            f"3MF file {source!r} contains no mesh objects",
            hint="Export the part as an object mesh (not only components) and try again.",
        )
    return path, data


def _out_path(rt: Runtime, source: Path, out_path: str) -> Path:
    out = rt.workspace.safe_path(out_path)
    if out.suffix.lower() != ".3mf":
        raise InvalidArgument(
            f"out_path must end in .3mf: {out_path!r}",
            hint="Choose a new workspace-relative .3mf path, e.g. edits/part-fixed.3mf.",
        )
    if out.resolve() == source.resolve():
        raise InvalidArgument(
            "out_path must differ from source",
            hint="Choose a different out_path; the source file is never overwritten in place.",
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def _params(
    axis: int, num_planes: int, min_hole_diameter: float, min_confidence: float
) -> InspectParams:
    if axis not in (0, 1, 2):
        raise InvalidArgument(f"axis must be 0, 1 or 2 (got {axis!r})")
    if not 1 <= num_planes <= 200:
        raise InvalidArgument(f"num_planes must be within 1..200 (got {num_planes!r})")
    if not math.isfinite(min_hole_diameter) or min_hole_diameter < 0:
        raise InvalidArgument("min_hole_diameter must be a finite number >= 0")
    if not math.isfinite(min_confidence) or not 0 <= min_confidence <= 1:
        raise InvalidArgument("min_confidence must be within 0..1")
    return InspectParams(
        num_planes=num_planes,
        min_hole_diameter=min_hole_diameter,
        min_confidence=min_confidence,
        axis=axis,
    )


def _hole_dict(hole: Any) -> dict[str, Any]:
    return {
        "hole_id": hole.hole_id,
        "diameter_mm": round(hole.diameter, 4),
        "center": [round(float(c), 4) for c in hole.center],
        "axis": hole.axis,
        "axis_min": round(hole.axis_min, 4),
        "axis_max": round(hole.axis_max, 4),
        "confidence": round(hole.confidence, 4),
        "vertex_count": hole.vertex_count,
    }


def _verify(rt: Runtime, out: Path) -> dict[str, Any]:
    """Re-parse a written file so a corrupt round-trip never reports success."""
    data = parse_3mf(str(out))
    return {
        "reparsed": True,
        "mesh_count": len(data.meshes),
        "watertight_meshes": sum(
            bool(get_mesh_info(mesh)["watertight"]) for mesh in data.meshes
        ),
    }


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="mesh_inspect",
        description=(
            "Read-only 3MF mesh report: per-object stats plus heuristically detected cylindrical "
            "holes (axis 0-2) with confidence and hole_id for mesh_hole_resize."
        ),
    )
    @tool_errors
    def mesh_inspect(
        source: str,
        axis: int = 0,
        num_planes: int = 20,
        min_hole_diameter: float = 0.5,
        min_confidence: float = 0.7,
    ) -> dict[str, Any]:
        params = _params(axis, num_planes, min_hole_diameter, min_confidence)
        path, data = _load(rt, source)
        objects: list[dict[str, Any]] = []
        for index, mesh in enumerate(data.meshes):
            holes = inspect_mesh(mesh, params)
            if len(holes) > 200:
                holes = holes[:200]
            objects.append(
                {
                    "mesh_index": index,
                    **get_mesh_info(mesh),
                    "holes": [_hole_dict(hole) for hole in holes],
                }
            )
        return tool_payload(
            source=rt.workspace.rel(path),
            sha256=_sha256(path),
            unit=data.unit,
            metadata=data.metadata,
            object_count=len(data.meshes),
            inspected_with={
                "axis": axis,
                "num_planes": num_planes,
                "min_hole_diameter": min_hole_diameter,
                "min_confidence": min_confidence,
            },
            objects=objects,
            honest_limits=_LIMITS_INSPECT,
        )

    @server.tool(
        name="mesh_compare",
        description=(
            "Read-only compare two 3MF files by mesh order: vertex/face counts, volume and "
            "watertight flags (not surface distance)."
        ),
    )
    @tool_errors
    def mesh_compare(source_a: str, source_b: str) -> dict[str, Any]:
        path_a, data_a = _load(rt, source_a)
        path_b, data_b = _load(rt, source_b)
        shared = min(len(data_a.meshes), len(data_b.meshes))
        objects = []
        for index in range(shared):
            mesh_a = data_a.meshes[index]
            mesh_b = data_b.meshes[index]
            objects.append(
                {
                    "mesh_index": index,
                    "a": get_mesh_info(mesh_a),
                    "b": get_mesh_info(mesh_b),
                    **compare_meshes(mesh_a, mesh_b),
                }
            )
        return tool_payload(
            source_a=rt.workspace.rel(path_a),
            source_b=rt.workspace.rel(path_b),
            mesh_count_a=len(data_a.meshes),
            mesh_count_b=len(data_b.meshes),
            compared=shared,
            only_in_a=len(data_a.meshes) - shared,
            only_in_b=len(data_b.meshes) - shared,
            objects=objects,
            honest_limits=_LIMITS_COMPARE,
        )

    @server.tool(
        name="mesh_repair",
        description=(
            "Edit a 3MF: merge duplicate vertices, drop degenerate faces, optionally fix winding, "
            'then write out_path. Writes: pass confirm="REPAIR <out_path>".'
        ),
    )
    @tool_errors
    def mesh_repair(
        source: str, out_path: str, confirm: str, fix_normals: bool = False
    ) -> dict[str, Any]:
        path, data = _load(rt, source)
        confirm_or_raise(confirm, f"REPAIR {out_path}")
        out = _out_path(rt, path, out_path)
        reports = []
        repaired_meshes = []
        for index, mesh in enumerate(data.meshes):
            repaired, report = repair_mesh(mesh)
            if fix_normals:
                repaired = fix_mesh_normals(repaired)
            repaired_meshes.append(repaired)
            reports.append({"mesh_index": index, **report, "normals_fixed": bool(fix_normals)})
        updated = replace(data, meshes=tuple(repaired_meshes), source_path=str(out))
        write_3mf(updated, str(out))
        return tool_payload(
            writes=True,
            source=rt.workspace.rel(path),
            out_path=rt.workspace.rel(out),
            source_sha256=_sha256(path),
            sha256=_sha256(out),
            bytes_written=out.stat().st_size,
            repaired_meshes=len(repaired_meshes),
            reports=reports,
            preserved_raw_entries=len(data.raw_entries),
            verification=_verify(rt, out),
            honest_limits=_LIMITS_EDIT,
        )

    @server.tool(
        name="mesh_hole_resize",
        description=(
            "Edit one 3MF mesh: scale the cylindrical holes whose hole_ids came from mesh_inspect "
            "(same axis/params) to target_diameter_mm, write out_path. "
            'Writes: pass confirm="RESIZE <out_path>".'
        ),
    )
    @tool_errors
    def mesh_hole_resize(
        source: str,
        out_path: str,
        hole_ids: list[int],
        target_diameter_mm: float,
        confirm: str,
        mesh_index: int = 0,
        axis: int = 0,
        num_planes: int = 20,
        min_hole_diameter: float = 0.5,
        min_confidence: float = 0.7,
    ) -> dict[str, Any]:
        params = _params(axis, num_planes, min_hole_diameter, min_confidence)
        if not hole_ids:
            raise InvalidArgument("hole_ids must contain at least one hole_id")
        if not math.isfinite(target_diameter_mm) or target_diameter_mm <= 0:
            raise InvalidArgument("target_diameter_mm must be a finite number > 0")
        path, data = _load(rt, source)
        confirm_or_raise(confirm, f"RESIZE {out_path}")
        out = _out_path(rt, path, out_path)
        if mesh_index < 0 or mesh_index >= len(data.meshes):
            raise InvalidArgument(
                f"mesh_index {mesh_index} is out of range (0..{len(data.meshes) - 1})",
                hint="Use mesh_inspect(source=...) to list mesh_index values.",
            )
        try:
            updated, changes = resize_holes(
                data, list(hole_ids), target_diameter_mm, mesh_index, params
            )
        except ValueError as exc:
            raise InvalidArgument(
                f"Cannot resize holes: {exc}",
                hint="Call mesh_inspect with the same axis/num_planes/min_* parameters and pass hole_id values from that result.",
            ) from exc
        write_3mf(updated, str(out))
        return tool_payload(
            writes=True,
            source=rt.workspace.rel(path),
            out_path=rt.workspace.rel(out),
            source_sha256=_sha256(path),
            sha256=_sha256(out),
            bytes_written=out.stat().st_size,
            mesh_index=mesh_index,
            hole_ids=list(hole_ids),
            target_diameter_mm=target_diameter_mm,
            changes=changes,
            preserved_raw_entries=len(data.raw_entries),
            verification=_verify(rt, out),
            honest_limits=_LIMITS_EDIT,
        )


__all__ = ["register"]
