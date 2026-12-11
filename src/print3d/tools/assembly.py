"""MCP tool: pairwise contact graph for a small multi-part assembly."""

from __future__ import annotations

import math
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assembly import (
    DEFAULT_GAP_MM,
    contact_graph,
    evaluate_pairs,
    graph_digest,
    resolve_parts,
)
from ..assets import AssetStore
from ..errors import InvalidArgument
from ..runtime import Runtime


def _number(value: Any, name: str, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidArgument(f"{name} must be a number")
    value = float(value)
    if not math.isfinite(value) or value < minimum:
        raise InvalidArgument(f"{name} must be >= {minimum:g}")
    return value


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_assembly",
        description=(
            "Measure a 2-6 part assembly and return its contact graph: every pair's "
            "minimum STEP/B-rep surface distance, common volume, and a status of "
            "contact (distance <= gap_mm), interference (shared volume) or clear. "
            "Parts must be built with model.step and placed in one coordinate frame. "
            "Pass pairs=[{id, a, b, min_gap_mm, allow_overlap, required}] to judge "
            "declared interfaces: only listed pairs are accepted or rejected, and "
            "a and b take asset_id or asset_id@revision. "
            "Advisory evidence, not assembly kinematics or a tolerance certificate."
        ),
    )
    def model_assembly(
        parts: list[dict[str, Any]],
        gap_mm: float = DEFAULT_GAP_MM,
        timeout_s: float = 180.0,
        pairs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        gap = _number(gap_mm, "gap_mm")
        timeout = _number(timeout_s, "timeout_s", minimum=1.0)
        store = AssetStore(rt.workspace)
        resolved, missing = resolve_parts(store, parts)
        if missing:
            return {
                "ok": True,
                "writes_performed": False,
                "status": "needs_evidence",
                "method": "step-brep-distance",
                "parts": [
                    {"asset_id": part.asset_id, "revision": part.revision} for part in resolved
                ],
                "missing": missing,
                "hint": "Build each part so model.step exists; STL-only revisions cannot be measured.",
            }
        digest = graph_digest(resolved, gap)
        workdir = rt.workspace.safe_path(f"cache/assembly/{digest}", create_parents=True)
        graph = contact_graph(
            resolved,
            gap_mm=gap,
            workdir=workdir,
            python=rt.loaded.config.cad.python or None,
            timeout_s=timeout,
        )
        summary = graph["summary"]
        if summary["unknown"]:
            verdict = "needs_evidence"
        elif summary["interference"]:
            verdict = "fail"
        elif summary["contact"]:
            verdict = "warn"
        else:
            verdict = "pass"
        acceptance = evaluate_pairs(graph, resolved, pairs) if pairs else None
        return {
            "ok": True,
            "writes_performed": False,
            "status": verdict,
            "method": "step-brep-distance",
            **graph,
            **({"acceptance": acceptance} if acceptance else {}),
            "hint": (
                "Contact means the surfaces are within gap_mm; interference means "
                "shared volume. Check the placement frame before trusting either."
            ),
        }


__all__ = ["register"]
