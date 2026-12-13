"""MCP tools: slicing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import GeometryRef, validate_asset_id
from ..config import TargetSettings
from ..errors import AdapterUnavailable, ErrorCode, InvalidArgument, Print3DError
from ..runner import JobRunner
from ..runtime import Runtime
from ..slicer_execution import cached_mesh_stats
from ..slicers import (
    BUILD_PLATES,
    PreparedProfiles,
    SliceOptions,
    SliceStore,
    build_command,
    find_slicer,
    new_slice_id,
    normalise_slicer,
    parse_machine_bed,
    probe_slicer,
    requests_process_material,
    resolve_profiles,
    validate_slice_id,
)
from .common import (
    _apply_slot,
    _printer_entry,
    _require_printable,
    _slice_options_from,
    confirm_or_raise,
    load_revision,
    tool_payload,
)


@dataclass(frozen=True)
class SliceRequest:
    """Everything resolved once before planning or running a slice."""

    target_name: str
    target: TargetSettings
    asset_id: str
    revision: str
    stl: Path
    options: SliceOptions | None
    slot: dict[str, Any] | None
    source: dict[str, Any]
    requested_options: dict[str, Any] | None = None

    @property
    def options_summary(self) -> dict[str, Any] | None:
        return self.options.resolved() if self.options is not None else None

    @property
    def profile_overrides(self) -> dict[str, dict[str, str]]:
        return {
            "process": self.options.process_overrides() if self.options is not None else {},
            "filament": self.options.filament_overrides() if self.options is not None else {},
        }


def prepare_slice(
    rt: Runtime,
    asset_id: str,
    target_name: str,
    revision: str = "",
    *,
    printer: str = "",
    slot: int = -1,
    options: dict[str, Any] | None = None,
    allow_open: bool = False,
    require_checkpoint: bool = False,
    action: str,
    requested_options: dict[str, Any] | None = None,
) -> SliceRequest:
    """Resolve target, model, print gate, options and printer slot."""

    validate_asset_id(asset_id)
    target = rt.loaded.config.target(target_name)
    # One request-scoped reference: the manifest check hashes the STL once and
    # the print gate and slice source record reuse that digest instead of
    # reading the same bytes again.  slicer_execution re-hashes at execution.
    geometry = GeometryRef()
    assets, _, rev, directory = load_revision(
        rt, asset_id, revision, not_found=True, geometry=geometry
    )
    stl = directory / "model.stl"
    gate = _require_printable(
        stl,
        allow_open=allow_open,
        action=action,
        workspace=rt.workspace,
        geometry=geometry,
    )
    checkpoint = assets.validation_state(asset_id, rev)
    if require_checkpoint:
        state = checkpoint.get("checkpoint")
        status = str((state or {}).get("status") or "")
        if checkpoint.get("stale") or status not in {"pass", "warn"}:
            reason = checkpoint.get("reason") or (f"validation status is {status or 'missing'}")
            raise Print3DError(
                f"{action} refused: {reason}",
                code=ErrorCode.NOT_PRINTABLE,
                hint=(
                    "Build the revision with a stored spec to create a validation "
                    "checkpoint, then fix any failing dimensions before slicing."
                ),
                details={"validation": checkpoint},
            )
    source = {
        "stl_sha256": geometry.sha256(),
        "allow_open": allow_open,
        "watertight": bool(gate["watertight"]),
        "validation": {
            "status": (checkpoint.get("checkpoint") or {}).get("status"),
            "stale": bool(checkpoint.get("stale")),
            "reason": checkpoint.get("reason") or "",
        },
        "checked_at": datetime.now(UTC).isoformat(),
    }

    chosen = _slice_options_from(options)
    chosen, slot_info = _apply_slot(
        rt,
        chosen,
        printer_id=printer,
        slot=slot,
        build_plate=chosen.build_plate if chosen is not None else "",
    )
    return SliceRequest(
        target_name=target_name,
        target=target,
        asset_id=asset_id,
        revision=rev,
        stl=stl,
        options=chosen,
        slot=slot_info,
        source=source,
        requested_options=(
            dict(requested_options)
            if requested_options is not None
            else (dict(options) if options is not None else None)
        ),
    )


def slice_capabilities(rt: Runtime) -> dict[str, Any]:
    targets: list[dict[str, Any]] = []
    default_binary = find_slicer()
    default_info = probe_slicer(default_binary, cache_root=rt.workspace.root)
    for name, configured in rt.loaded.config.targets.items():
        problems: list[str] = []
        adapter_name = normalise_slicer(configured.slicer)
        adapter_known = rt.registry.has("slicer", adapter_name)
        try:
            binary = find_slicer(configured.slicer_path, adapter=adapter_name)
        except Print3DError as exc:
            binary = None
            problems.append(exc.message)
        if not adapter_known:
            problems.append(f"no slicer adapter registered for {configured.slicer!r}")
        info = (
            probe_slicer(binary, adapter=adapter_name, cache_root=rt.workspace.root)
            if binary is not None
            else None
        )
        if info is None:
            problems.append("no slicer binary found")
        else:
            problems.extend(info.problems)
        resolved: dict[str, Any] = {}
        bed = None
        try:
            machine, process, filaments = resolve_profiles(configured)
            resolved = {
                "machine": str(machine),
                "process": str(process),
                "filament": [str(item) for item in filaments],
            }
            bed = parse_machine_bed(machine)
        except Print3DError as exc:
            problems.append(exc.message)
        targets.append(
            {
                "name": name,
                "printer_model": configured.printer_model,
                "slicer": configured.slicer,
                "adapter_known": adapter_known,
                "binary": str(binary) if binary is not None else None,
                "version": info.version if info is not None else None,
                "profiles": resolved,
                "bed_mm": list(bed) if bed else None,
                "overrides": dict(configured.overrides or {}),
                "timeout_s": configured.timeout_s,
                "ready": not problems,
                "problems": problems,
            }
        )
    return tool_payload(
        slicer=default_info.to_dict(),
        targets=targets,
        configured=len(targets),
        ready=sum(1 for item in targets if item["ready"]),
        build_plates=[
            {"id": key, "label": value["label"], "bed_adjust_c": value["adjust"]}
            for key, value in BUILD_PLATES.items()
        ],
        hint=(
            "Add targets.<name> in config.json with machine/process/filament "
            "preset paths; see README."
        ),
    )


def slice_plan(
    rt: Runtime,
    request: SliceRequest,
    *,
    printer: str = "",
) -> dict[str, Any]:
    configured = request.target
    chosen = request.options
    options_summary = request.options_summary
    problems: list[str] = []
    binary = None
    adapter = None
    adapter_name = normalise_slicer(configured.slicer)
    try:
        adapter = rt.registry.create("slicer", adapter_name)
        binary = adapter.find(configured.slicer_path)
    except Print3DError as exc:
        problems.append(exc.message)
    info = (
        adapter.probe(binary, cache_root=rt.workspace.root)
        if adapter is not None and binary is not None
        else None
    )
    if binary is None:
        problems.append("no slicer binary found")
    elif info is not None:
        problems.extend(info.problems)
    machine, process, filaments = resolve_profiles(configured)
    bed = parse_machine_bed(machine)
    checks = cached_mesh_stats(request.stl)
    warnings: list[str] = []
    if adapter_name == "prusaslicer" and (
        configured.overrides or requests_process_material(chosen)
    ):
        warnings.append(
            "PrusaSlicer applies .ini profiles only: process/material option overrides "
            "were not written to the JSON preset. Put the values in a copied .ini profile."
        )
    elif configured.overrides or chosen is not None:
        warnings.append(
            "overrides are applied to a private copy of the vendor presets at slice time"
        )
    if bed is None:
        warnings.append(
            "bed size is not in the machine preset (it may be inherited); "
            'slice(action="run") reads it from the produced G-code instead'
        )
    if bed and checks.get("bbox_mm"):
        width, depth = bed
        bbox = checks["bbox_mm"]
        if bbox[0] > width or bbox[1] > depth:
            warnings.append(
                f"model footprint {bbox[0]:.1f}x{bbox[1]:.1f} mm exceeds the "
                f"{width:.0f}x{depth:.0f} mm bed"
            )
    prepared = PreparedProfiles(
        machine=machine,
        process=process,
        filament=filaments,
        datadir=Path(configured.datadir).expanduser() if configured.datadir else None,
        options=options_summary,
        toolhead=int(chosen.toolhead) if chosen is not None else 0,
        bed_mm=bed,
    )
    command = (
        build_command(
            binary,
            prepared,
            stl=request.stl,
            outdir=rt.workspace.slices_dir / "plan" / "output",
            supports_statistics=bool(info and info.supports_statistics),
            adapter=adapter_name,
        )
        if binary is not None
        else []
    )
    printer_cfg = _printer_entry(rt, printer) if printer else None
    calibration = dict(printer_cfg.flow_calibration or {}) if printer_cfg else {}
    return tool_payload(
        asset_id=request.asset_id,
        revision=request.revision,
        target=request.target_name,
        printer_model=configured.printer_model,
        slicer=info.to_dict() if info is not None else None,
        profiles=prepared.to_dict(),
        options=request.requested_options,
        effective_options=options_summary,
        slot=request.slot,
        flow_calibration={
            "trim_unused_tools": bool(calibration.get("trim_unused_tools")),
            "tool_macros": list(calibration.get("tool_macros") or []),
        },
        profile_overrides=request.profile_overrides,
        bed_mm=list(bed) if bed else None,
        checks=checks,
        command=command,
        ready=not problems,
        problems=problems,
        warnings=warnings,
        confirm=f"SLICE {request.asset_id} {request.target_name}",
        hint="Run slice(action='run') with the confirm string above; the job is async.",
    )


def slice_run(
    rt: Runtime,
    request: SliceRequest,
    *,
    confirm: str,
    printer: str = "",
    timeout_s: float = 0,
) -> dict[str, Any]:
    asset_id = request.asset_id
    target_name = request.target_name
    confirm_or_raise(confirm, f"SLICE {asset_id} {target_name}")
    configured = request.target
    adapter_name = normalise_slicer(configured.slicer)
    adapter = rt.registry.create("slicer", adapter_name)
    binary = adapter.find(configured.slicer_path)
    if binary is None:
        raise AdapterUnavailable(
            "No slicer found",
            hint="Install the configured slicer, or set targets.<name>.slicer_path.",
        )
    info = probe_slicer(binary, adapter=adapter_name, cache_root=rt.workspace.root)
    if not info.found:
        raise AdapterUnavailable(
            f"Slicer did not start: {binary}",
            hint="; ".join(info.problems) or "Run it once from the GUI to finish setup.",
        )
    budget = float(timeout_s or configured.timeout_s)
    slice_id = new_slice_id()
    slice_dir = rt.workspace.slices_dir / slice_id
    printer_cfg = _printer_entry(rt, printer) if printer else None
    options_summary = request.options_summary

    def work(job_id: str) -> dict[str, Any]:
        rt.store.set_progress(job_id, 0.1)
        result = adapter.slice(
            request.stl,
            configured,
            slice_dir,
            timeout_s=budget,
            slicer_path=configured.slicer_path,
            options=request.options,
            flow_calibration=printer_cfg.flow_calibration if printer_cfg else None,
            slots=printer_cfg.slots if printer_cfg else None,
            toolhead_count=printer_cfg.toolheads if printer_cfg else None,
            cache_root=rt.workspace.root,
            stl_sha256=str(request.source.get("stl_sha256") or ""),
        )
        store = SliceStore(rt.workspace)
        record = store.save_result(
            slice_id=slice_id,
            asset_id=asset_id,
            revision=request.revision,
            target_name=target_name,
            target=configured,
            result=result,
            slicer=info,
            source=request.source,
            options=request.requested_options,
            effective_options=options_summary,
        )
        if not result.ok:
            raise AdapterUnavailable(
                result.error or "Slicing failed",
                hint=result.hint,
                details={
                    "slice_id": slice_id,
                    "exit_code": result.exit_code,
                    "timed_out": result.timed_out,
                },
            )
        return {
            "slice_id": slice_id,
            "statistics": result.statistics,
            "metadata": result.metadata,
            "checks": result.checks,
            "gcode": record.get("gcode"),
            "duration_s": round(result.duration_s, 2),
            "warnings": result.warnings,
            "reused": bool(result.metadata.get("reused")),
            "cache": "hit" if result.metadata.get("reused") else "miss",
        }

    runner = rt.runner or JobRunner(rt.store)
    job = runner.submit(
        "slice.run",
        work,
        params={
            "asset_id": asset_id,
            "revision": request.revision,
            "target": target_name,
            "printer": printer or None,
            "slot": request.slot,
            "options": request.requested_options,
            "effective_options": options_summary,
        },
        provider=target_name,
    )
    return tool_payload(
        writes=True,
        job_id=job.id,
        slice_id=slice_id,
        target=target_name,
        printer_model=configured.printer_model,
        options=request.requested_options,
        effective_options=options_summary,
        slot=request.slot,
        timeout_s=budget,
        hint=(
            f"Poll job_status({job.id}); on success call "
            f'slice(action="inspect", slice_id={slice_id}) for the G-code metadata.'
        ),
    )


def slice_inspect(rt: Runtime, slice_id: str) -> dict[str, Any]:
    validate_slice_id(slice_id)
    store = SliceStore(rt.workspace)
    record = store.load(slice_id)
    directory = store.directory(slice_id)
    gcode_name = (record.get("gcode") or {}).get("file")
    gcode = directory / gcode_name if gcode_name else None
    gcode_payload = dict(record.get("gcode") or {})
    if gcode is not None:
        gcode_payload["path"] = str(gcode)
        gcode_payload["present"] = gcode.is_file()
    reused = bool((record.get("metadata") or {}).get("reused"))
    return tool_payload(
        slice=record,
        directory=str(directory),
        gcode=gcode_payload or None,
        reused=reused,
        cache="hit" if reused else "miss",
    )


def _control_int(value: Any, name: str, default: int) -> int:
    if value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise InvalidArgument(f"invalid slice options: {name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        raise InvalidArgument(f"invalid slice options: {name} must be an integer") from None


def _control_timeout(value: Any) -> float:
    if value == "":
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InvalidArgument("invalid slice options: timeout_s must be a number")
    try:
        timeout = float(value)
    except (TypeError, ValueError, OverflowError):
        raise InvalidArgument("invalid slice options: timeout_s must be a number") from None
    if not math.isfinite(timeout) or timeout < 0:
        raise InvalidArgument("invalid slice options: timeout_s must be finite and non-negative")
    return timeout


def dispatch(
    rt: Runtime,
    action: str,
    *,
    asset_id: str = "",
    target: str = "",
    confirm: str = "",
    slice_id: str = "",
    revision: str = "",
    options: dict[str, Any] | None = None,
    require_checkpoint: bool = False,
) -> dict[str, Any]:
    if action == "capabilities":
        return slice_capabilities(rt)
    if action == "inspect":
        return slice_inspect(rt, slice_id)
    if action not in {"plan", "run"}:
        raise InvalidArgument(
            f"unknown slice action {action!r}",
            hint="Use action=capabilities|inspect|plan|run.",
        )

    if options is not None and not isinstance(options, dict):
        raise InvalidArgument("invalid slice options: options must be an object")
    pool = dict(options or {})
    try:
        asset = asset_id or str(pool.pop("asset_id", "") or "")
        target_name = target or str(pool.pop("target", "") or "")
        rev = revision or str(pool.pop("revision", "") or "")
        printer_name = str(pool.pop("printer", "") or "")
        slot_number = _control_int(pool.pop("slot", -1), "slot", -1)
        allow_open = pool.pop("allow_open", False)
        if not isinstance(allow_open, bool):
            raise InvalidArgument("invalid slice options: allow_open must be a boolean")
        require_checkpoint = pool.pop("require_checkpoint", require_checkpoint)
        if not isinstance(require_checkpoint, bool):
            raise InvalidArgument("invalid slice options: require_checkpoint must be a boolean")
        timeout = _control_timeout(pool.pop("timeout_s", 0))
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidArgument(f"invalid slice options: {exc}") from None
    if action == "run":
        confirm_or_raise(confirm, f"SLICE {asset} {target_name}")
    request = prepare_slice(
        rt,
        asset,
        target_name,
        rev,
        printer=printer_name,
        slot=slot_number,
        options=pool or None,
        allow_open=allow_open,
        require_checkpoint=require_checkpoint,
        action=f"slice_{action}",
        requested_options=options,
    )
    if action == "plan":
        return slice_plan(rt, request, printer=printer_name)
    return slice_run(
        rt,
        request,
        confirm=confirm,
        printer=printer_name,
        timeout_s=timeout,
    )


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="slice",
        description=(
            "Slicer entry point: action=capabilities|inspect|plan|run. plan/run take asset_id,"
            " target, options={material, layer_height, infill, infill_density, walls, bed_temp,"
            " nozzle_temp, ...}; watertight-gated; require_checkpoint=True needs a fresh"
            " passing validation. run needs confirm='SLICE <asset_id> <target>' and returns a"
            " job_id (poll job_status)."
        ),
    )
    def slice_tool(
        action: str = "capabilities",
        asset_id: str = "",
        target: str = "",
        confirm: str = "",
        slice_id: str = "",
        revision: str = "",
        options: dict[str, Any] | None = None,
        require_checkpoint: bool = False,
    ) -> dict[str, Any]:
        return dispatch(
            rt,
            action,
            asset_id=asset_id,
            target=target,
            confirm=confirm,
            slice_id=slice_id,
            revision=revision,
            options=options,
            require_checkpoint=require_checkpoint,
        )


__all__ = [
    "SliceRequest",
    "dispatch",
    "prepare_slice",
    "slice_capabilities",
    "slice_inspect",
    "slice_plan",
    "slice_run",
]
