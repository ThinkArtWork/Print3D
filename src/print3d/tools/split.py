"""MCP tool: split a parametric part into assembly pieces with dowel holes."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assembly import contact_graph, graph_digest, resolve_parts
from ..assets import INPUT_STEP, AssetStore, validate_name
from ..cad import run_script
from ..errors import InvalidArgument, Print3DError
from ..runtime import Runtime, tool_error
from ..script_policy import check_script, summarise
from ..split import normalise_cuts, part_script
from .common import _asset_viewer, confirm_or_raise

_COUNT = re.compile(r"SPLIT_COUNT=(\d+)")
_DRILLED = re.compile(r"SPLIT_DRILLED=(\d+)")


def _verdict(summary: dict[str, Any]) -> str:
    if summary["unknown"]:
        return "needs_evidence"
    if summary["interference"]:
        return "fail"
    if summary["contact"]:
        return "warn"
    return "pass"


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_split",
        description=(
            "Split a built parametric revision into assembly pieces along 1-3 "
            "planar cuts, back each piece with its own asset/revision, drill "
            "matched dowel holes on the mating faces and return the assembly "
            "contact graph. gap_mm pulls each piece back by half the gap so the "
            "pieces assemble with clearance; connector={type:'dowel', diameter, "
            "depth, clearance} adds one coaxial pin hole per cut face. Cuts are "
            "physical: two parallel planes make three pieces. Only build123d "
            "revisions with model.step can be split; mesh assets are refused. "
            "WRITES assets: confirm must be exactly 'SPLIT <asset_id>'."
        ),
    )
    def model_split(
        asset_id: str,
        confirm: str,
        cuts: list[dict[str, Any]],
        revision: str = "",
        gap_mm: float = 0.2,
        connector: dict[str, Any] | None = None,
        name: str = "",
        timeout_s: float = 180.0,
    ) -> Any:
        expected = f"SPLIT {asset_id}"
        confirm_or_raise(confirm, expected)
        timeout = 180.0 if not isinstance(timeout_s, (int, float)) else float(timeout_s)
        if timeout < 10.0 or timeout > 3600.0:
            raise InvalidArgument("timeout_s must be between 10 and 3600 seconds")
        store = AssetStore(rt.workspace)
        try:
            manifest = store.load(asset_id)
            kind = manifest.get("kind", "build123d")
            if kind != "build123d":
                raise InvalidArgument(
                    f"Asset {asset_id} was produced by {kind} and cannot be split here",
                    hint=(
                        "model_split cuts a stored STEP. Mesh assets need a Blender split "
                        "(blender_scene with a reviewed script); build the part "
                        "parametrically when assembly fits matter."
                    ),
                )
            target = revision or store.latest_written(manifest)
            record = store.revision_record(manifest, target)
            if record.get("status") != "built":
                raise InvalidArgument(
                    f"Revision {target} of {asset_id} is not built",
                    hint="Build it first: model_build(asset_id=...).",
                )
            step = store.revision_dir(asset_id, target) / "model.step"
            if not step.is_file():
                raise InvalidArgument(
                    f"Revision {target} of {asset_id} has no model.step",
                    hint="Re-run model_build so the STEP is exported, then split.",
                )
            normalised = normalise_cuts(cuts, gap_mm=gap_mm, connector=connector)
            raw_base = name or f"{manifest.get('name') or 'part'}-parts"
            base_name = validate_name(raw_base[:37].strip("-_") or "part")
        except Print3DError as exc:
            return tool_error(exc)

        def build_piece(index: int) -> dict[str, Any]:
            piece_name = validate_name(f"{base_name[:38]}-{index + 1}")
            script = part_script(normalised, index)
            checks = summarise(check_script(script))
            if not checks["ok"]:
                raise InvalidArgument(
                    "The generated split script failed safety checks",
                    details={"issues": checks["errors"]},
                )
            part_manifest = store.create(piece_name)
            part_id = part_manifest["asset_id"]
            revision_record = store.add_revision(
                part_id,
                script,
                prompt=(
                    f"Split piece {index + 1} of {asset_id} revision {target} "
                    f"({len(normalised)} cuts, gap {float(gap_mm):g} mm)"
                ),
                model="mcp-split",
                modeler="mcp-split",
                kind="build123d",
            )
            piece_revision = revision_record["revision"]
            store.store_input(part_id, piece_revision, step)
            script_path, _ = store.read_script(part_id, piece_revision)
            workdir = rt.workspace.safe_path(
                f"cache/split/{part_id}_{piece_revision}_{secrets.token_hex(4)}",
                create_parents=True,
            )
            result = run_script(
                script_path,
                workdir=workdir,
                input_step=store.revision_dir(part_id, piece_revision) / INPUT_STEP,
                timeout_s=timeout,
                python=rt.loaded.config.cad.python,
            )
            if not result.ok:
                store.fail_revision(
                    part_id,
                    piece_revision,
                    error=result.error or "Split build failed",
                    hint=result.hint,
                    build=result.to_dict(),
                )
                return {
                    "ok": False,
                    "asset_id": part_id,
                    "name": piece_name,
                    "revision": piece_revision,
                    "error": result.error,
                    "stderr_tail": result.stderr[-1200:],
                }
            stored: dict[str, Path] = {}
            for value in result.artifacts.values():
                path = Path(value)
                if path.is_file():
                    stored[f"model{path.suffix or '.stl'}"] = path
            store.record_build(part_id, piece_revision, build=result.to_dict(), artifacts=stored)
            count = _COUNT.search(result.stdout)
            drilled = _DRILLED.search(result.stdout)
            build = store.revision_record(store.load(part_id), piece_revision).get("build") or {}
            viewer = _asset_viewer(rt, store, store.load(part_id), selected=piece_revision)
            return {
                "ok": True,
                "asset_id": part_id,
                "name": piece_name,
                "revision": piece_revision,
                "piece_count": int(count.group(1)) if count else len(normalised) + 1,
                "holes": int(drilled.group(1)) if drilled else 0,
                "volume_mm3": (build.get("checks") or {}).get("volume_mm3"),
                "viewer_file": viewer.get("viewer_file", ""),
            }

        pieces: list[dict[str, Any]] = []
        errors: list[str] = []
        try:
            first = build_piece(0)
        except Print3DError as exc:
            return tool_error(exc)
        except Exception as exc:  # a broken build must not look like a crash
            return {
                "ok": False,
                "writes_performed": True,
                "error": str(exc) or exc.__class__.__name__,
                "hint": "The first piece failed; read stderr from the build above.",
            }
        if not first["ok"]:
            return {
                "ok": False,
                "writes_performed": True,
                "parts": [first],
                "error": first["error"],
                "hint": "The first piece failed to build; check the cut planes and the STEP.",
            }
        pieces.append(first)
        total = int(first["piece_count"])
        for index in range(1, total):
            try:
                piece = build_piece(index)
            except Print3DError as exc:
                errors.append(str(exc))
                break
            pieces.append(piece)
            if not piece["ok"]:
                break

        built = [piece for piece in pieces if piece["ok"]]
        if len(built) != total or any(not piece["ok"] for piece in pieces):
            failed = [piece for piece in pieces if not piece["ok"]]
            return {
                "ok": False,
                "writes_performed": True,
                "status": "needs_evidence",
                "pieces_expected": total,
                "pieces_built": len(built),
                "parts": pieces,
                "error": (failed[0].get("error") if failed else "") or "; ".join(errors) or "split incomplete",
                "hint": (
                    "The split is incomplete: earlier pieces stay as their own assets. "
                    "Read the failed piece's stderr, fix the cuts, then split the parent again."
                ),
            }

        assembly: dict[str, Any] | None = None
        if len(built) >= 2:
            try:
                resolved, missing = resolve_parts(
                    store,
                    [{"asset_id": piece["asset_id"], "revision": piece["revision"]} for piece in built],
                )
                if not missing:
                    digest = graph_digest(resolved, float(gap_mm))
                    graph = contact_graph(
                        resolved,
                        gap_mm=float(gap_mm),
                        workdir=rt.workspace.safe_path(f"cache/assembly/{digest}", create_parents=True),
                        python=rt.loaded.config.cad.python or None,
                        timeout_s=timeout,
                    )
                    assembly = {
                        "status": _verdict(graph["summary"]),
                        "method": "step-brep-distance",
                        "gap_mm": float(gap_mm),
                        **graph,
                    }
            except Exception as exc:  # assembly evidence is advisory
                assembly = {
                    "status": "needs_evidence",
                    "error": str(exc) or exc.__class__.__name__,
                }

        status = "pass"
        if assembly and assembly.get("status") in {"fail", "needs_evidence"}:
            status = assembly["status"]
        return {
            "ok": True,
            "writes_performed": True,
            "status": status,
            "parent": {"asset_id": asset_id, "revision": target},
            "cuts": normalised,
            "gap_mm": float(gap_mm),
            "pieces_expected": total,
            "pieces_built": len(built),
            "parts": pieces,
            "assembly": assembly,
            "hint": (
                "Each piece is its own asset (open its viewer_file). Read assembly for "
                "contact/interference; then slice the pieces individually. A pin hole is "
                "drilled on both sides at the same point; check the dowel diameter against "
                "the hole diameter printed in cuts[].connector."
            ),
        }


__all__ = ["register"]
