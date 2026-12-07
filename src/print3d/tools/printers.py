"""MCP tools: printers."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import AssetStore
from ..config import (
    PrinterSettings,
    remove_printer,
    save_printer,
)
from ..errors import (
    ConfigError,
    InvalidArgument,
    NotFound,
    Print3DError,
    error_payload,
)
from ..jobs import sha256_file
from ..locks import (
    acquire,
    clear_marker,
    read_marker,
    release,
    send_key,
    write_marker,
)
from ..printers import (
    build_printer,
    normalise_flow_calibration,
    normalise_slots,
    slot_differences,
    validate_http_config,
    validate_printer_id,
)
from ..runtime import Runtime, tool_error
from ..slicers import (
    SliceStore,
    normalise_build_plate,
    validate_slice_id,
)
from ..tiers import allows
from .common import (
    _printer_capabilities,
    _printer_entry,
    _require_printable,
    confirm_or_raise,
)


def register(server: FastMCP, rt: Runtime) -> None:
    def _refuse_open_slice(runtime: Runtime, record: dict[str, Any]) -> None:
        """Re-check the source mesh: allow_open at slice time must not reach a printer."""
        asset_id = str(record.get("asset_id") or "")
        if not asset_id:
            return
        assets = AssetStore(runtime.workspace)
        revision = str(record.get("revision") or "")
        if not revision:
            revision = assets.latest_usable(assets.load(asset_id))
        if not revision:
            return
        stl = assets.revision_dir(asset_id, revision) / "model.stl"
        if stl.is_file():
            _require_printable(str(stl), allow_open=False, action="send")

    @server.tool(
        name="printer_list",
        description=(
            "List configured printers with adapter, model, address, toolheads, filament "
            "slots (material/colour) and whether an API key is available. Read-only (no "
            "network probe)."
        ),
    )
    def printer_list() -> dict[str, Any]:
        try:
            entries = []
            for entry in rt.loaded.config.printers:
                key_env = entry.password_env or entry.access_code_env or entry.api_key_env
                key = rt.secrets.provider_key(entry.id, api_key_env=key_env)
                entries.append(
                    {
                        "id": entry.id,
                        "adapter": entry.adapter,
                        "adapter_known": rt.registry.has("printer", entry.adapter.lower()),
                        "model": entry.model,
                        "base_url": entry.base_url,
                        "serial": entry.serial,
                        "storage": entry.storage,
                        "toolheads": entry.toolheads,
                        "slots": list(entry.slots or []),
                        "build_plate": entry.build_plate or None,
                        "build_plates": list(entry.build_plates or []),
                        "plate_keys": list(entry.plate_keys or []),
                        "flow_calibration_configured": bool(
                            (entry.flow_calibration or {}).get("enable_gcode")
                        ),
                        "enabled": entry.enabled,
                        "has_key": bool(key),
                        "key_source": rt.secrets.key_source(entry.id, api_key_env=key_env),
                    }
                )
            return {
                "ok": True,
                "writes_performed": False,
                "printers": entries,
                "count": len(entries),
                "config_path": str(rt.loaded.path or rt.workspace.config_path),
                "hint": (
                    "Call printer_status(id) to test a connection, or printer_save to "
                    "add or update one."
                ),
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="printer_probe_slots",
        description=(
            "Ask the printer which filament is loaded in each toolhead/slot (vendor, "
            "material, colour, whether a spool is present) and return it in the exact "
            "shape printers[].slots expects, plus the printer_save arguments to apply it. "
            "Read-only: nothing is written to config.json. Moonraker/Klipper printers "
            "report this; other adapters raise an adapter_unavailable error."
        ),
    )
    def printer_probe_slots(printer_id: str) -> dict[str, Any]:
        try:
            validate_printer_id(printer_id)
            entry = _printer_entry(rt, printer_id)
            adapter = build_printer(entry, secrets=rt.secrets)
            report = adapter.filament_slots()
            slots = list(report.get("slots") or [])
            arguments: dict[str, Any] = {
                "printer_id": entry.id,
                "confirm": f"SAVE PRINTER {entry.id}",
                "adapter": entry.adapter,
                "base_url": entry.base_url or "",
                "model": entry.model or "",
                "toolheads": entry.toolheads,
                "slots": slots,
            }
            differences = slot_differences(entry.slots or [], slots)
            return {
                "ok": True,
                "writes_performed": False,
                "printer_id": entry.id,
                "source": report.get("source"),
                "toolheads": entry.toolheads,
                "slots": slots,
                "loaded": list(report.get("loaded") or []),
                "changed": bool(differences),
                "differences": differences,
                "warnings": list(report.get("warnings") or []),
                "suggested_arguments": arguments,
                "hint": (
                    "Call printer_save with suggested_arguments to store this table."
                    if differences
                    else "config.json already matches the printer; nothing to update."
                ),
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="printer_status",
        description=(
            "Query one printer's live state (state, filename, progress, temperatures), "
            "configured build plate and any printer-stored flow calibration factors, "
            "through its adapter. Read-only."
        ),
    )
    def printer_status(printer_id: str) -> dict[str, Any]:
        try:
            validate_printer_id(printer_id)
            entry = _printer_entry(rt, printer_id)
            adapter = build_printer(entry, secrets=rt.secrets)
            state = adapter.status()
            calibration = None
            reader = getattr(adapter, "flow_calibration", None)
            if callable(reader):
                try:
                    calibration = reader()
                except Print3DError as exc:
                    calibration = {
                        "source": None,
                        "factors": {},
                        "error": error_payload(exc),
                    }
            return {
                "ok": True,
                "writes_performed": False,
                "printer": {
                    "id": entry.id,
                    "adapter": entry.adapter,
                    "model": entry.model,
                    "base_url": entry.base_url,
                    "toolheads": entry.toolheads,
                    "slots": list(entry.slots or []),
                    "build_plate": entry.build_plate or None,
                    "build_plates": list(entry.build_plates or []),
                },
                "capabilities": _printer_capabilities(entry, adapter=adapter),
                "state": state.to_dict(),
                "build_plate": entry.build_plate or state.build_plate,
                "build_plate_source": (
                    "config" if entry.build_plate else ("firmware" if state.build_plate else None)
                ),
                "flow_calibration": calibration,
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="printer_save",
        description=(
            "Add or update a printer in config.json (upsert). slots is a list of "
            "{material, color, name?, toolhead?} entries in G-code tool order (T0 first); "
            "single-nozzle AMS machines use one slot per AMS slot. build_plates restricts "
            "the plate ids this printer accepts; plate_keys lists JSON fields to auto-detect "
            "the plate; flow_calibration configures vendor calibration G-code / factors URL. "
            "mode='merge' (default) keeps omitted fields from an existing printer; "
            "mode='replace' writes exactly this call. WRITES the config: "
            "confirm must be exactly 'SAVE PRINTER <printer_id>'. Adapters: moonraker, "
            "octoprint, bambu_lan, prusalink, http."
        ),
    )
    def printer_save(
        printer_id: str,
        confirm: str,
        adapter: str | None = None,
        base_url: str = "",
        model: str = "",
        toolheads: int = 0,
        serial: str = "",
        api_key_env: str = "",
        access_code_env: str = "",
        username: str = "",
        password_env: str = "",
        storage: str = "",
        http: dict[str, Any] | None = None,
        slots: list[dict[str, Any]] | None = None,
        build_plate: str = "",
        build_plates: list[str] | None = None,
        plate_keys: list[str] | None = None,
        flow_calibration: dict[str, Any] | None = None,
        enabled: bool | None = None,
        mode: str = "merge",
    ) -> dict[str, Any]:
        try:
            validate_printer_id(printer_id)
            expected = f"SAVE PRINTER {printer_id}"
            confirm_or_raise(confirm, expected)
            style = (mode or "merge").strip().lower()
            if style not in {"merge", "replace"}:
                raise InvalidArgument(
                    f"Unknown mode {mode!r}",
                    hint="mode='merge' keeps omitted fields; mode='replace' writes the call as-is.",
                )
            existing = (
                next(
                    (item for item in rt.loaded.config.printers if item.id == printer_id),
                    None,
                )
                if style == "merge"
                else None
            )
            chosen = (adapter or (existing.adapter if existing else "moonraker")).lower()
            known_adapters = rt.registry.names("printer")
            if chosen not in known_adapters:
                raise InvalidArgument(
                    f"Unknown printer adapter: {adapter}",
                    hint=f"Supported adapters: {', '.join(known_adapters)}",
                )
            address = base_url.strip() or (existing.base_url if existing else "") or ""
            if not address:
                raise InvalidArgument(
                    "base_url is required",
                    hint=("Moonraker: http://printer.local:7125 ; OctoPrint: http://printer.local"),
                )

            def keep(value: str, previous: str | None) -> str | None:
                return value.strip() or previous

            heads = int(toolheads) if toolheads else int(existing.toolheads if existing else 1)
            if not 1 <= heads <= 9:
                raise InvalidArgument(
                    "toolheads must be between 1 and 9",
                    hint="Snapmaker U1 has 4 toolheads; a Bambu X3D-style machine can have 9.",
                )
            if chosen == "bambu_lan" and not (serial.strip() or (existing.serial if existing else "")):
                raise InvalidArgument(
                    "bambu_lan printers need a serial",
                    hint="Find the serial under Settings > Device on the printer (or in Bambu Studio).",
                )
            supplied = {
                "http": http is not None,
                "slots": slots is not None,
                "build_plates": build_plates is not None,
                "plate_keys": plate_keys is not None,
                "flow_calibration": flow_calibration is not None,
            }
            merged_http = http if http is not None else dict(existing.http or {}) if existing else {}
            if chosen == "http":
                validate_http_config(merged_http)
            slot_table = (
                normalise_slots(slots, toolheads=heads)
                if slots is not None
                else list(existing.slots or []) if existing else []
            )
            plate = normalise_build_plate(build_plate) or (existing.build_plate if existing else "")
            if build_plates is None and existing is not None:
                build_plates = list(existing.build_plates or [])
            if plate_keys is None and existing is not None:
                plate_keys = list(existing.plate_keys or [])
            if flow_calibration is None and existing is not None:
                flow_calibration = dict(existing.flow_calibration or {})
            supported_plates = [normalise_build_plate(str(item)) for item in (build_plates or [])]
            plate_key_list = [str(item).strip() for item in (plate_keys or []) if str(item).strip()]
            calibration = normalise_flow_calibration(flow_calibration)
            values: dict[str, Any] = {
                "id": printer_id,
                "adapter": chosen,
                "base_url": address,
                "model": keep(model, existing.model if existing else None),
                "toolheads": heads,
                "serial": keep(serial, existing.serial if existing else None),
                "enabled": bool(enabled) if enabled is not None else bool(existing.enabled if existing else True),
                "api_key_env": keep(api_key_env, existing.api_key_env if existing else None),
                "access_code_env": keep(access_code_env, existing.access_code_env if existing else None),
                "username": keep(username, existing.username if existing else None),
                "password_env": keep(password_env, existing.password_env if existing else None),
                "storage": storage.strip() or (existing.storage if existing else "local"),
                "http": merged_http,
                "slots": slot_table,
                "build_plate": plate,
                "build_plates": supported_plates,
                "plate_keys": plate_key_list,
                "flow_calibration": calibration,
                "timeout_s": existing.timeout_s if existing else 30.0,
            }
            if style == "merge":
                patch: dict[str, Any] = {"id": printer_id}
                if adapter:
                    patch["adapter"] = chosen
                if base_url.strip():
                    patch["base_url"] = address
                for key, value in (
                    ("model", model),
                    ("serial", serial),
                    ("api_key_env", api_key_env),
                    ("access_code_env", access_code_env),
                    ("username", username),
                    ("password_env", password_env),
                    ("storage", storage),
                ):
                    if value.strip():
                        patch[key] = value.strip()
                if build_plate.strip():
                    patch["build_plate"] = plate
                if toolheads:
                    patch["toolheads"] = heads
                if enabled is not None:
                    patch["enabled"] = bool(enabled)
                for key, present in supplied.items():
                    if present:
                        patch[key] = values[key]
                path = save_printer(rt.loaded, patch=patch)
                saved = next(
                    (item for item in rt.loaded.config.printers if item.id == printer_id),
                    existing,
                )
                printer_payload = (
                    saved.model_dump(mode="json", exclude_none=True) if saved else {}
                )
            else:
                entry = PrinterSettings(**values)
                path = save_printer(rt.loaded, entry)
                printer_payload = entry.model_dump(mode="json", exclude_none=True)
            return {
                "ok": True,
                "writes_performed": True,
                "mode": style,
                "printer": printer_payload,
                "config_path": str(path),
                "hint": f"Call printer_status({printer_id!r}) to test the connection.",
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="printer_remove",
        description=(
            "Remove a printer from config.json. WRITES the config: confirm must be "
            "exactly 'REMOVE PRINTER <printer_id>'."
        ),
    )
    def printer_remove(printer_id: str, confirm: str) -> dict[str, Any]:
        try:
            validate_printer_id(printer_id)
            expected = f"REMOVE PRINTER {printer_id}"
            confirm_or_raise(confirm, expected)
            _printer_entry(rt, printer_id)
            path = remove_printer(rt.loaded, printer_id)
            return {
                "ok": True,
                "writes_performed": True,
                "printer_id": printer_id,
                "config_path": str(path),
                "hint": "printer_list shows the remaining printers.",
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="send",
        description=(
            "Upload a successful slice's G-code to a printer and, by default, start "
            "the print. The printer must be idle and its model must match the slice "
            "target. flow_calibrate=True asks a Moonraker printer to run its own flow/"
            "pressure-advance calibration at print start (SET_PRINT_PREFERENCES "
            "FLOW_CALIBRATE=1). confirm must be exactly 'PRINT <printer_id> <slice_id>'. "
            "Runs as an async job (poll job_status)."
        ),
    )
    def send(
        slice_id: str,
        printer_id: str,
        confirm: str,
        start: bool = True,
        flow_calibrate: bool = False,
    ) -> dict[str, Any]:
        try:
            validate_slice_id(slice_id)
            validate_printer_id(printer_id)
            expected = f"PRINT {printer_id} {slice_id}"
            confirm_or_raise(confirm, expected)
            store = SliceStore(rt.workspace)
            record = store.load(slice_id)
            if not record.get("ok"):
                raise InvalidArgument(
                    f"Slice {slice_id} did not succeed; nothing to send",
                    details={"error": record.get("error")},
                    hint="Fix the model or target and call slice_run again.",
                )
            gcode_name = (record.get("gcode") or {}).get("file")
            if not gcode_name:
                raise NotFound(
                    f"Slice {slice_id} has no G-code recorded",
                    hint="Slice again with slice_run.",
                )
            gcode = store.directory(slice_id) / gcode_name
            if not gcode.is_file():
                raise NotFound(
                    f"G-code file is missing: {gcode}",
                    hint="Slice again; the file may have been removed.",
                )
            _refuse_open_slice(rt, record)
            entry = _printer_entry(rt, printer_id)
            sliced_for = record.get("printer_model")
            if entry.model and sliced_for and entry.model != sliced_for:
                raise InvalidArgument(
                    f"Slice was made for {sliced_for!r} but printer {printer_id} is "
                    f"{entry.model!r}",
                    hint="Slice with a target whose printer_model matches this printer.",
                )
            used = [int(item) for item in (record.get("metadata") or {}).get("toolheads", [])]
            material = str((record.get("options") or {}).get("material") or "").upper()
            slots = list(entry.slots or [])
            slot_checks: list[dict[str, Any]] = []
            material_warnings: list[str] = []
            if slots:
                if used and max(used) >= len(slots):
                    raise InvalidArgument(
                        f"G-code uses tool T{max(used)} but printer {printer_id} has "
                        f"{len(slots)} configured filament slot(s)",
                        details={"toolheads_used": used, "slots": len(slots)},
                        hint="Add the slot with printer_save(slots=[...]).",
                    )
                for tool in used:
                    meta = slots[tool]
                    slot_material = str(meta.get("material") or "").upper()
                    if slot_material and material and slot_material != material:
                        raise InvalidArgument(
                            f"G-code asks for {material} on T{tool}, but printer "
                            f"{printer_id} slot {tool} holds {slot_material}",
                            details={
                                "toolhead": tool,
                                "slot_material": slot_material,
                                "gcode_material": material,
                                "color": meta.get("color"),
                            },
                            hint=(
                                "Load the requested material, or re-slice with "
                                f"printer={printer_id!r}, slot=<the slot holding {material}>."
                            ),
                        )
                    slot_checks.append(
                        {
                            "toolhead": tool,
                            "material": slot_material or None,
                            "color": meta.get("color"),
                            "matches": not (slot_material and material)
                            or slot_material == material,
                        }
                    )
            else:
                if used and max(used) >= entry.toolheads:
                    raise InvalidArgument(
                        f"G-code uses tool T{max(used)} but printer {printer_id} declares "
                        f"{entry.toolheads} toolhead(s)",
                        details={"toolheads_used": used, "configured": entry.toolheads},
                        hint=(
                            "Set the toolhead count with printer_save(toolheads=...), or "
                            "declare material slots with printer_save(slots=[...])."
                        ),
                    )
                material_warnings.append(
                    "printer has no filament-slot metadata; material/colour cannot be verified"
                )
            adapter = build_printer(entry, secrets=rt.secrets)
            gcode_sha256 = sha256_file(gcode)
            key = send_key(
                printer_id,
                slice_id,
                gcode_sha256,
                start=bool(start),
                flow_calibrate=bool(flow_calibrate),
            )
            # Serialise the check-then-submit sequence: two concurrent send calls
            # must not both observe an idle printer and both start a print.
            try:
                lock, token = acquire(rt.workspace, printer_id)
            except InvalidArgument:
                # A concurrent send already holds the lock. If it is this same
                # send, answer idempotently instead of making the caller retry.
                marker = read_marker(rt.workspace, key)
                prior = None
                if marker:
                    try:
                        prior = rt.store.load(str(marker.get("job_id") or ""))
                    except Print3DError:
                        prior = None
                if prior is not None and prior.state in {"queued", "running", "succeeded"}:
                    return {
                        "ok": True,
                        "writes_performed": False,
                        "duplicate": True,
                        "job_id": prior.id,
                        "state": prior.state,
                        "printer_id": printer_id,
                        "slice_id": slice_id,
                        "hint": (
                            "This exact send is already in flight; "
                            f"poll job_status({prior.id!r}) instead of sending again."
                        ),
                    }
                raise
            submitted = False
            try:
                state = adapter.status()
                if state.busy:
                    raise InvalidArgument(
                        f"Printer {printer_id} is busy ({state.state})",
                        hint="Wait for it to finish, or call printer_cancel first.",
                    )
                if not state.ready:
                    raise InvalidArgument(
                        f"Printer {printer_id} is not ready ({state.state})",
                        hint=(
                            "Only online printers in idle/ready/standby/finished accept "
                            "a new job; check printer_status."
                        ),
                    )
                if flow_calibrate:
                    configured = bool((entry.flow_calibration or {}).get("enable_gcode")) and hasattr(
                        adapter, "set_flow_calibrate"
                    )
                    if not configured:
                        raise InvalidArgument(
                            f"printer {printer_id} has no flow-calibration command configured",
                            hint=(
                                "Set printers[].flow_calibration.enable_gcode to your firmware "
                                "macro (for Snapmaker U1: "
                                "'SET_PRINT_PREFERENCES FLOW_CALIBRATE=1'), then printer_save."
                            ),
                        )
                marker = read_marker(rt.workspace, key)
                if marker:
                    prior = None
                    try:
                        prior = rt.store.load(str(marker.get("job_id") or ""))
                    except Print3DError:
                        prior = None
                    if prior is not None and prior.state in {"queued", "running", "succeeded"}:
                        return {
                            "ok": True,
                            "writes_performed": False,
                            "duplicate": True,
                            "job_id": prior.id,
                            "state": prior.state,
                            "printer_id": printer_id,
                            "slice_id": slice_id,
                            "hint": (
                                f"This exact send was already submitted; "
                                f"poll job_status({prior.id!r}) instead of sending again."
                            ),
                        }
                    clear_marker(rt.workspace, key)
                remote_name = f"{slice_id}.gcode"
                runner = rt.runner
                if runner is None:  # pragma: no cover - Runtime always builds one
                    raise ConfigError("No job runner is available")

                def work(job_id: str) -> dict[str, Any]:
                    try:
                        # The idempotency marker is written before the first
                        # network call: if the job dies, a retry is allowed; if
                        # it succeeds, a retry returns this job.
                        write_marker(
                            rt.workspace,
                            key,
                            job_id=job_id,
                            printer_id=printer_id,
                            slice_id=slice_id,
                            gcode_sha256=gcode_sha256,
                        )
                        # Second confirmation: the printer may have become busy
                        # between preflight and the worker actually running.
                        current = adapter.status()
                        if current.busy:
                            raise InvalidArgument(
                                f"Printer {printer_id} became busy ({current.state}) "
                                "before the upload started",
                                hint="Wait for it to finish, then send again.",
                            )
                        if not current.ready:
                            raise InvalidArgument(
                                f"Printer {printer_id} is not ready ({current.state}) "
                                "before the upload started",
                                hint="Check printer_status, then send again.",
                            )
                        if sha256_file(gcode) != gcode_sha256:
                            raise InvalidArgument(
                                "The G-code changed after preflight; refusing to upload it",
                                hint="Slice again, then call send with the new slice_id.",
                            )
                        if flow_calibrate:
                            rt.store.set_progress(
                                job_id, 0.1, message="enabling flow calibration"
                            )
                            adapter.set_flow_calibrate(True)
                        rt.store.set_progress(job_id, 0.2, message="uploading G-code")
                        uploaded = adapter.upload(gcode, name=remote_name)
                        rt.store.set_progress(job_id, 0.7, message="starting print")
                        if start:
                            adapter.start(uploaded)
                        return {
                            "printer_id": printer_id,
                            "slice_id": slice_id,
                            "filename": uploaded,
                            "started": bool(start),
                            "flow_calibrate": bool(flow_calibrate),
                            "printer_state_before": state.to_dict(),
                            "slot_checks": slot_checks,
                            "material_warnings": material_warnings,
                            "bytes": gcode.stat().st_size,
                            "sha256": gcode_sha256,
                            "idempotency_key": key,
                        }
                    finally:
                        release(lock, token)

                job = runner.submit(
                    "print.send",
                    work,
                    params={
                        "printer_id": printer_id,
                        "slice_id": slice_id,
                        "start": bool(start),
                        "flow_calibrate": bool(flow_calibrate),
                        "slot_checks": slot_checks,
                        "idempotency_key": key,
                    },
                    provider=printer_id,
                )
                submitted = True
                return {
                    "ok": True,
                    "writes_performed": True,
                    "job_id": job.id,
                    "printer_id": printer_id,
                    "slice_id": slice_id,
                    "filename": remote_name,
                    "started": bool(start),
                    "flow_calibrate": bool(flow_calibrate),
                    "printer_state": state.to_dict(),
                    "slot_checks": slot_checks,
                    "material_warnings": material_warnings,
                    "hint": f"Poll job_status({job.id!r}) for the upload/start result.",
                }
            finally:
                if not submitted:
                    release(lock, token)
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="printer_cancel",
        description=(
            "Cancel the current print on a printer. WRITES to the printer: confirm "
            "must be exactly 'CANCEL PRINT <printer_id>'."
        ),
    )
    def printer_cancel(printer_id: str, confirm: str) -> dict[str, Any]:
        try:
            validate_printer_id(printer_id)
            expected = f"CANCEL PRINT {printer_id}"
            confirm_or_raise(confirm, expected)
            entry = _printer_entry(rt, printer_id)
            adapter = build_printer(entry, secrets=rt.secrets)
            adapter.cancel()
            return {
                "ok": True,
                "writes_performed": True,
                "printer_id": printer_id,
                "cancelled": True,
                "hint": f"Call printer_status({printer_id!r}) to confirm it is idle.",
            }
        except Print3DError as exc:
            return tool_error(exc)

    @server.tool(
        name="printer",
        description=(
            "Printer entry point: action=list|status|probe_slots|save|remove|cancel. "
            "list/status/probe_slots are read-only. save/remove/cancel write and need "
            "confirm='SAVE PRINTER <id>'|'REMOVE PRINTER <id>'|'CANCEL PRINT <id>'; "
            "they are refused under the core tier. Pass save fields such as adapter, "
            "base_url, model, toolheads, slots, build_plate in config={...}."
        ),
    )
    def printer(
        action: str = "list",
        printer_id: str = "",
        confirm: str = "",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if action == "list":
            return printer_list()
        if action == "status":
            return printer_status(printer_id)
        if action == "probe_slots":
            return printer_probe_slots(printer_id)
        if action not in {"save", "remove", "cancel"}:
            return tool_error(
                InvalidArgument(
                    f"unknown printer action {action!r}",
                    hint="Use action=list|status|probe_slots|save|remove|cancel.",
                )
            )
        if not allows(getattr(server, "_print3d_tier", "all"), "printer_save"):
            return tool_error(
                InvalidArgument(
                    f"printer action {action!r} writes; it is not available in the core tier",
                    hint="Run the server with --tier standard or --tier all.",
                )
            )
        try:
            if action == "remove":
                return printer_remove(printer_id, confirm)
            if action == "cancel":
                return printer_cancel(printer_id, confirm)
            fields = {key: value for key, value in (config or {}).items() if key != "confirm"}
            fields.setdefault("printer_id", printer_id)
            fields["confirm"] = confirm
            return printer_save(**fields)
        except TypeError as exc:
            return tool_error(
                InvalidArgument(f"invalid printer config: {exc}", hint="See printer_save fields.")
            )
