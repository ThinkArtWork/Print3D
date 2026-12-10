"""MCP resources and prompts.

Resources expose the workspace as read-only JSON so a host can show a printer
list, an asset, a job or the capability report without spending tool calls.
Prompts turn the two common conversations (design a part, diagnose a print)
into a short, reproducible script that names the safety contract.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP

from .assets import AssetStore, validate_asset_id
from .capabilities import build_capabilities
from .jobs import JobStore, validate_job_id
from .runtime import Runtime

MAX_ASSETS = 100


def _dumps(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str)


def register_resources(server: FastMCP, rt: Runtime) -> None:
    """Register static and templated read-only resources."""

    @server.resource(
        "print3d://printers",
        name="print3d-printers",
        title="Configured printers",
        description=(
            "Printers from config.json with adapter, model, toolhead count and filament "
            "slots. Read-only; it does not probe the network."
        ),
        mime_type="application/json",
    )
    def printers() -> str:
        items = []
        for printer in rt.loaded.config.printers:
            if not printer.enabled:
                continue
            items.append(
                {
                    "id": printer.id,
                    "model": printer.model,
                    "adapter": printer.adapter,
                    "base_url": printer.base_url,
                    "toolheads": printer.toolheads,
                    "slots": printer.slots,
                    "build_plate": printer.build_plate,
                    "storage": printer.storage,
                }
            )
        return _dumps({"ok": True, "count": len(items), "printers": items})

    @server.resource(
        "print3d://assets",
        name="print3d-assets",
        title="Recent assets",
        description=f"Up to {MAX_ASSETS} most recent asset revisions, newest first.",
        mime_type="application/json",
    )
    def assets() -> str:
        store = AssetStore(rt.workspace)
        items = store.list(limit=MAX_ASSETS)
        return _dumps({"ok": True, "count": len(items), "assets": items})

    @server.resource(
        "print3d://assets/{asset_id}",
        name="print3d-asset",
        title="Asset detail",
        description="One asset manifest, its revisions and the latest revision checks.",
        mime_type="application/json",
    )
    def asset(asset_id: str) -> str:
        validate_asset_id(asset_id)
        manifest = AssetStore(rt.workspace).load(asset_id)
        return _dumps({"ok": True, "asset": manifest})

    @server.resource(
        "print3d://jobs/{job_id}",
        name="print3d-job",
        title="Job detail",
        description="State, progress, timestamps and result of one asynchronous job.",
        mime_type="application/json",
    )
    def job(job_id: str) -> str:
        validate_job_id(job_id)
        record = JobStore(rt.workspace).load(job_id)
        return _dumps({"ok": True, "job": record.to_dict()})

    @server.resource(
        "print3d://capabilities",
        name="print3d-capabilities",
        title="Capability report",
        description="What this installation can do right now: CAD, render, slicers, printers.",
        mime_type="application/json",
    )
    def capabilities() -> str:
        report = build_capabilities(rt.loaded, rt.secrets, rt.registry)
        return _dumps(report)


def register_prompts(server: FastMCP, rt: Runtime) -> None:
    """Register the design/review/repair prompts."""

    @server.prompt(
        name="design_part",
        title="Design a printable part",
        description="Turn a functional requirement into a measured, sliced and checked part.",
    )
    def design_part(
        description: str,
        dimensions: str = "",
        material: str = "",
        printer: str = "",
    ) -> str:
        target = printer or (
            rt.loaded.config.printers[0].id
            if rt.loaded.config.printers
            else "the configured printer"
        )
        return (
            "Design a printable part with Print3D.\n\n"
            f"Requirement: {description}\n"
            f"Nominal dimensions: {dimensions or 'not given; choose sensible functional values'}\n"
            f"Material: {material or 'whatever is loaded'}\n"
            f"Printer: {target}\n\n"
            "Work in this order:\n"
            "0. Call route(acceptance=..., decomposable=..., reference=...) before any "
            "geometry: it chooses between a build123d script, a Blender scene, a "
            "generated mesh and a hybrid, and says whether to ask the user first. "
            "Follow the recommendation; an organic or photographed subject does not "
            "belong in a feature tree. If it answers fallback=true, no route that can "
            "reproduce the reference is runnable here: say what the unblock list asks "
            "for, keep the reference image attached with reference=..., and build the "
            "parametric approximation only if the user accepts one.\n"
            "1. Call capabilities and read the configured targets/printers.\n"
            "2. Parametric route: write a build123d script with PARAMS in millimetres, "
            "base on z=0, one watertight solid; call model_write(name=..., spec=..., "
            "route=record) with named dimensions and (when they matter) hole "
            "diameter/count/position. Blender route: call blender_scene(action=..."
            "'build', script=..., spec=..., route=record) and read its evidence. Mesh "
            "route: generate(action='cloud') then mesh_fit.\n"
            "3. Call model_build, then model_preview; compare with the requirement.\n"
            "4. Call model_measure and model_validate; fix the script while any "
            "measured dimension or feature is out of tolerance. On a Blender or mesh "
            "route, read the evidence block instead and call model_likeness.\n"
            "5. Call printability_check, then slice(action='plan'); only "
            "slice(action='run') and send after the plan reports ready.\n\n"
            "Never guess a measured value: measure it, or mark it as an assumption "
            "with evidence 'assumed'. Sending to a printer requires the exact "
            "confirm string and the user's approval."
        )

    @server.prompt(
        name="review_print",
        title="Review a print before sending",
        description="Check a built revision against its spec and slice plan.",
    )
    def review_print(asset_id: str, revision: str = "", target: str = "") -> str:
        return (
            f"Review asset {asset_id}"
            f"{f' revision {revision}' if revision else ''} before printing.\n\n"
            "1. Call model_show to read the script, spec and build checks.\n"
            "2. Call model_validate (the stored spec is used automatically) and "
            "model_measure; report any fail/needs_evidence and the measured values.\n"
            "3. Call printability_check with the target and list blocking issues.\n"
            f"4. Call slice(action='plan'){f' with target={target!r}' if target else ''} and "
            "confirm ready=true, the bed fit and the estimated time/material.\n"
            "5. Stop and ask the user before slice(action='run') or send. Summarise: measured "
            "dimensions, spec status, printability issues, slice plan warnings."
        )

    @server.prompt(
        name="repair_print",
        title="Diagnose a print failure",
        description="Turn a failed print into one measured change, not a rewrite.",
    )
    def repair_print(asset_id: str, issue: str, revision: str = "") -> str:
        return (
            f"A print of asset {asset_id}"
            f"{f' revision {revision}' if revision else ''} failed: {issue}\n\n"
            "1. Call model_show and read the revision's spec, checks and script.\n"
            "2. Call model_measure; compare wall thickness, hole sizes/positions and "
            "overhangs with the intended values. State which measurement explains "
            "the failure and which do not.\n"
            "3. Propose one change at a time (wall, clearance, orientation, support, "
            "temperature), with the expected measured effect.\n"
            "4. Write the change as a new revision (asset_id=..., not a new asset), "
            "build it and validate it again.\n"
            "5. Ask before reprinting. Do not claim the fix worked until the new "
            "revision passes model_validate and slice(action='plan')."
        )

    @server.prompt(
        name="choose_recipe",
        title="Start from a recipe",
        description="Pick a built-in parametric recipe and adapt it instead of starting blank.",
    )
    def choose_recipe(requirement: str) -> str:
        return (
            f"Pick a starting point for: {requirement}\n\n"
            "1. Call recipe(action='list') and read the parameters and engine of the "
            "closest recipe (build123d: bracket, enclosure, adapter, spacer, "
            "calibration; Blender: knob, cable_clip, rounded_tray).\n"
            "2. Call recipe(action='render') with your dimensions; it returns a "
            "script plus a suggested spec without writing files.\n"
            "3. Review the script and spec, then store it: engine='cad' goes to "
            "model_write + model_build, engine='blender' goes to "
            "blender_scene(action='build').\n"
            "Do not edit the generated script blindly: every number must come from "
            "the requirement or a stated assumption."
        )


__all__ = ["register_prompts", "register_resources"]
