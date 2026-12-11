"""MCP tool: pairwise contact graph for a small multi-part assembly."""

from __future__ import annotations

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
from ..runtime import Runtime
from .common import contact_verdict, number_value, tool_payload


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_assembly",
        description=(
            "Read-only 2-6 part assembly measure: pairwise STEP surface distance, common"
            " volume, contact/interference/clear;"
            " pairs=[{id,a,b,min_gap_mm,allow_overlap,required}] (a/b = asset_id or"
            " asset_id@revision). Advisory."
        ),
    )
    def model_assembly(
        parts: list[dict[str, Any]],
        gap_mm: float = DEFAULT_GAP_MM,
        timeout_s: float = 180.0,
        pairs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        gap = number_value(gap_mm, "gap_mm")
        timeout = number_value(timeout_s, "timeout_s", minimum=1.0)
        store = AssetStore(rt.workspace)
        resolved, missing = resolve_parts(store, parts)
        if missing:
            return tool_payload(
                status="needs_evidence",
                method="step-brep-distance",
                parts=[
                    {"asset_id": part.asset_id, "revision": part.revision} for part in resolved
                ],
                missing=missing,
                hint="Build each part so model.step exists; STL-only revisions cannot be measured.",
            )
        digest = graph_digest(resolved, gap)
        workdir = rt.workspace.safe_path(f"cache/assembly/{digest}", create_parents=True)
        graph = contact_graph(
            resolved,
            gap_mm=gap,
            workdir=workdir,
            python=rt.loaded.config.cad.python or None,
            timeout_s=timeout,
        )
        verdict = contact_verdict(graph["summary"])
        acceptance = evaluate_pairs(graph, resolved, pairs) if pairs else None
        return tool_payload(
            status=verdict,
            method="step-brep-distance",
            **graph,
            **({"acceptance": acceptance} if acceptance else {}),
            hint=(
                "Contact means the surfaces are within gap_mm; interference means "
                "shared volume. Check the placement frame before trusting either."
            ),
        )


__all__ = ["register"]
