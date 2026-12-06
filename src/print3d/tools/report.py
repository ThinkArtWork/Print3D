"""MCP tool: human-readable L1 acceptance report."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import validate_asset_id
from ..errors import ConfirmationMismatch, Print3DError
from ..report import build_report
from ..runtime import Runtime, tool_error


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_report",
        description=(
            "Write a self-contained report.html next to a built revision: spec verdict, "
            "measured dimensions/features, wall confidence, printability and the latest "
            "slice record. Pass note= to record a review note, and compare_revision= to "
            "add a before/after table. Open in a browser; print to PDF to share one page."
        ),
    )
    def model_report(
        asset_id: str,
        confirm: str,
        revision: str = "",
        note: str = "",
        compare_revision: str = "",
    ) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            expected = f"REPORT {asset_id}"
            if confirm != expected:
                raise ConfirmationMismatch(
                    f"confirm must be exactly {expected!r}",
                    details={"expected": expected},
                )
            result = build_report(
                rt,
                asset_id,
                revision,
                note=note,
                compare_revision=compare_revision,
            )
            rt.record_write(result["file"])
            return result
        except Print3DError as exc:
            return tool_error(exc)


__all__ = ["register"]
