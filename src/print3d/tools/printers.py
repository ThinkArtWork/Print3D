"""MCP tools: printers.

``dispatch`` owns the tier gate and the MCP error boundary; the module-level
action functions are internal helpers and must not be registered directly.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from mcp.server.fastmcp import FastMCP

from .. import bambu_connect
from ..assets import AssetStore
from ..bambu import build_3mf
from ..config import (
    PrinterSettings,
    remove_printer,
    save_printer,
)
from ..errors import (
    AdapterUnavailable,
    ConfigError,
    InvalidArgument,
    NotFound,
    Print3DError,
    error_payload,
)
from ..jobs import sha256_file
from ..locks import (
    acquire,
    read_marker,
    release,
    send_key,
    write_marker,
)
from ..printer_http import same_origin
from ..printers import (
    build_printer,
    normalise_flow_calibration,
    normalise_slots,
    printer_credential_role,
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
from ..tiers import normalise_tier
from ..workspace import atomic_write_bytes
from .common import (
    POLL_SUMMARY_HINT,
    _printer_capabilities,
    _printer_entry,
    _require_printable,
    confirm_or_raise,
    tool_payload,
)


def _close_adapter(adapter: Any) -> None:
    """Release an adapter's pooled HTTP client.

    ``close`` is looked up dynamically because test doubles and third-party
    adapters are not required to implement it.
    """
    close = getattr(adapter, "close", None)
    if callable(close):
        close()


@contextmanager
def _open_adapter(rt: Runtime, entry: PrinterSettings) -> Iterator[Any]:
    """Build one adapter for one tool call and always release its client."""
    adapter = build_printer(entry, secrets=rt.secrets)
    try:
        yield adapter
    finally:
        _close_adapter(adapter)


def printer_list(rt: Runtime) -> dict[str, Any]:
    entries = []
    for entry in rt.loaded.config.printers:
        role = printer_credential_role(entry)
        key_source = rt.secrets.printer_secret_source(entry.id, role) if role else None
        if key_source is None and (entry.adapter or "").lower() == "http":
            # Basic/digest report the password role, but the shared HTTP client
            # also sends an api_key as X-Api-Key when one is configured.
            key_source = rt.secrets.printer_secret_source(entry.id, "api_key")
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
                "has_key": key_source is not None,
                "key_source": key_source,
            }
        )
    return tool_payload(
        printers=entries,
        count=len(entries),
        config_path=str(rt.loaded.path or rt.workspace.config_path),
        hint=(
            'Call printer(action="status", printer_id=id) to test a connection, or printer(action="save") to '
            "add or update one."
        ),
    )


def printer_probe_slots(rt: Runtime, printer_id: str) -> dict[str, Any]:
    validate_printer_id(printer_id)
    entry = _printer_entry(rt, printer_id)
    with _open_adapter(rt, entry) as adapter:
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
    return tool_payload(
        printer_id=entry.id,
        source=report.get("source"),
        toolheads=entry.toolheads,
        slots=slots,
        loaded=list(report.get("loaded") or []),
        changed=bool(differences),
        differences=differences,
        warnings=list(report.get("warnings") or []),
        suggested_arguments=arguments,
        hint=(
            "Call printer(action='save') with suggested_arguments to store this table."
            if differences
            else "config.json already matches the printer; nothing to update."
        ),
    )


def printer_status(rt: Runtime, printer_id: str) -> dict[str, Any]:
    validate_printer_id(printer_id)
    entry = _printer_entry(rt, printer_id)
    with _open_adapter(rt, entry) as adapter:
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
    capabilities = _printer_capabilities(entry, adapter=adapter)
    return tool_payload(
        printer={
            "id": entry.id,
            "adapter": entry.adapter,
            "model": entry.model,
            "base_url": entry.base_url,
            "toolheads": entry.toolheads,
            "slots": list(entry.slots or []),
            "build_plate": entry.build_plate or None,
            "build_plates": list(entry.build_plates or []),
        },
        capabilities=capabilities,
        state=state.to_dict(),
        build_plate=entry.build_plate or state.build_plate,
        build_plate_source="config"
        if entry.build_plate
        else ("firmware" if state.build_plate else None),
        flow_calibration=calibration,
    )


def printer_save(
    rt: Runtime,
    printer_id: str,
    confirm: str,
    adapter: str | None = None,
    base_url: str = "",
    model: str = "",
    toolheads: int = 0,
    serial: str = "",
    username: str = "",
    storage: str = "",
    http: dict[str, Any] | None = None,
    slots: list[dict[str, Any]] | None = None,
    build_plate: str = "",
    build_plates: list[str] | None = None,
    plate_keys: list[str] | None = None,
    flow_calibration: dict[str, Any] | None = None,
    enabled: bool | None = None,
    mode: str = "merge",
    operator: bool = False,
) -> dict[str, Any]:
    validate_printer_id(printer_id)
    expected = f"SAVE PRINTER {printer_id}"
    confirm_or_raise(confirm, expected)
    style = (mode or "merge").strip().lower()
    if style not in {"merge", "replace"}:
        raise InvalidArgument(
            f"Unknown mode {mode!r}",
            hint="mode='merge' keeps omitted fields; mode='replace' writes the call as-is.",
        )
    current = next(
        (item for item in rt.loaded.config.printers if item.id == printer_id),
        None,
    )
    existing = current if style == "merge" else None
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
    if rt.secrets.printer_has_any_secret(printer_id) and not operator:
        # A printer with credentials in the printer-only namespace is
        # operator-managed: the tool must not be able to point those
        # credentials at another origin (including remove -> re-add for a new
        # or edited base_url).  Same-origin edits and non-URL fields are fine.
        # ``operator`` marks the loopback dashboard, which acts as the trusted
        # operator and enforces its own credential policy before calling in.
        if current is None:
            raise InvalidArgument(
                f"Printer {printer_id} already has stored credentials; add its config.json entry as the operator",
                hint=(
                    "A credential exists in PRINT3D_PRINTER_* or secrets.json printers.<id>. "
                    "Create or change its config.json entry by hand; tool save cannot choose "
                    "the origin for an existing credential."
                ),
            )
        if not same_origin(current.base_url, address):
            raise InvalidArgument(
                f"Printer {printer_id} has stored credentials; changing base_url requires editing config.json as the operator",
                hint=(
                    "The credential is bound to the current base_url origin. Edit "
                    "printers[].base_url in config.json directly, or remove its credential first."
                ),
            )

    def keep(value: str, previous: str | None) -> str | None:
        return value.strip() or previous

    if isinstance(toolheads, bool) or (isinstance(toolheads, float) and not toolheads.is_integer()):
        raise InvalidArgument("invalid printer config: toolheads must be an integer")
    try:
        heads = int(toolheads) if toolheads else int(existing.toolheads if existing else 1)
    except (TypeError, ValueError) as exc:
        raise InvalidArgument(
            "invalid printer config: toolheads must be an integer",
            hint="See printer(action='save') fields.",
        ) from exc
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
    supplied_calibration = flow_calibration is not None
    merged_http = http if http is not None else dict(existing.http or {}) if existing else {}
    if chosen == "http":
        validate_http_config(merged_http, base_url=address)
    if slots is not None and not isinstance(slots, list):
        raise InvalidArgument("invalid printer config: slots must be a list of objects")
    slot_table = (
        normalise_slots(slots, toolheads=heads)
        if slots is not None
        else list(existing.slots or [])
        if existing
        else []
    )
    plate = normalise_build_plate(build_plate) or (existing.build_plate if existing else "")
    if build_plates is None and existing is not None:
        build_plates = list(existing.build_plates or [])
    if plate_keys is None and existing is not None:
        plate_keys = list(existing.plate_keys or [])
    if flow_calibration is None and existing is not None:
        flow_calibration = dict(existing.flow_calibration or {})
    if build_plates is not None and not isinstance(build_plates, list):
        raise InvalidArgument("invalid printer config: build_plates must be a list of strings")
    if plate_keys is not None and not isinstance(plate_keys, list):
        raise InvalidArgument("invalid printer config: plate_keys must be a list of strings")
    supported_plates = [normalise_build_plate(str(item)) for item in (build_plates or [])]
    plate_key_list = [str(item).strip() for item in (plate_keys or []) if str(item).strip()]
    calibration = normalise_flow_calibration(flow_calibration, allow_gcode=not supplied_calibration)
    if current is not None:
        # G-code is operator-only: a tool save may update the other calibration
        # settings but it never erases the operator's enable/disable commands.
        prior = current.flow_calibration if isinstance(current.flow_calibration, dict) else {}
        for gcode_key in ("enable_gcode", "disable_gcode"):
            if prior.get(gcode_key):
                calibration[gcode_key] = prior[gcode_key]
    factors_url = str(calibration.get("factors_url") or "").strip()
    if factors_url and not same_origin(address, factors_url):
        raise InvalidArgument(
            "flow_calibration.factors_url must be same-origin with base_url",
            hint="Use a path on the printer's configured base_url.",
        )
    values: dict[str, Any] = {
        "id": printer_id,
        "adapter": chosen,
        "base_url": address,
        "model": keep(model, existing.model if existing else None),
        "toolheads": heads,
        "serial": keep(serial, existing.serial if existing else None),
        "enabled": bool(enabled)
        if enabled is not None
        else bool(existing.enabled if existing else True),
        "username": keep(username, existing.username if existing else None),
        "storage": storage.strip() or (existing.storage if existing else "local"),
        "http": merged_http,
        "slots": slot_table,
        "build_plate": plate,
        "build_plates": supported_plates,
        "plate_keys": plate_key_list,
        "flow_calibration": calibration,
        "timeout_s": existing.timeout_s if existing else 30.0,
        # Operator-only TLS settings are preserved across tool saves (replace
        # included): the tool can neither set nor clear them.
        "tls_ca_file": current.tls_ca_file if current else None,
        "tls_insecure": bool(current.tls_insecure) if current else False,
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
            ("username", username),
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
        printer_payload = saved.model_dump(mode="json", exclude_none=True) if saved else {}
    else:
        entry = PrinterSettings(**values)
        path = save_printer(rt.loaded, entry)
        printer_payload = entry.model_dump(mode="json", exclude_none=True)
    return tool_payload(
        writes=True,
        mode=style,
        printer=printer_payload,
        config_path=str(path),
        hint=f'Call printer(action="status", printer_id={printer_id!r}) to test the connection.',
    )


def printer_remove(rt: Runtime, printer_id: str, confirm: str) -> dict[str, Any]:
    validate_printer_id(printer_id)
    expected = f"REMOVE PRINTER {printer_id}"
    confirm_or_raise(confirm, expected)
    _printer_entry(rt, printer_id)
    path = remove_printer(rt.loaded, printer_id)
    return tool_payload(
        writes=True,
        printer_id=printer_id,
        config_path=str(path),
        hint="printer(action='list') shows the remaining printers.",
    )


def printer_cancel(rt: Runtime, printer_id: str, confirm: str) -> dict[str, Any]:
    validate_printer_id(printer_id)
    expected = f"CANCEL PRINT {printer_id}"
    confirm_or_raise(confirm, expected)
    entry = _printer_entry(rt, printer_id)
    with _open_adapter(rt, entry) as adapter:
        adapter.cancel()
    return tool_payload(
        writes=True,
        printer_id=printer_id,
        cancelled=True,
        hint=f'Call printer(action="status", printer_id={printer_id!r}) to confirm it is idle.',
    )


_PRINTER_SAVE_SIGNATURE = inspect.signature(printer_save)
_PRINTER_ACTIONS = "list|status|probe_slots|save|remove|cancel"


def dispatch(
    rt: Runtime,
    action: str = "list",
    printer_id: str = "",
    confirm: str = "",
    config: dict[str, Any] | None = None,
    *,
    tier: str = "all",
) -> dict[str, Any]:
    """Route one grouped printer action.

    Raises ``Print3DError`` for invalid input; the MCP boundary
    (``tool_errors``) turns it into the structured error envelope.
    """

    if action == "list":
        return printer_list(rt)
    if action == "status":
        return printer_status(rt, printer_id)
    if action == "probe_slots":
        return printer_probe_slots(rt, printer_id)
    if action not in {"save", "remove", "cancel"}:
        raise InvalidArgument(
            f"unknown printer action {action!r}",
            hint=f"Use action={_PRINTER_ACTIONS}.",
        )
    if normalise_tier(tier) == "core":
        raise InvalidArgument(
            f"printer action {action!r} writes; it is not available in the core tier",
            hint="Run the server with --tier standard or --tier all.",
        )
    if action == "remove":
        return printer_remove(rt, printer_id, confirm)
    if action == "cancel":
        return printer_cancel(rt, printer_id, confirm)

    if config is not None and not isinstance(config, dict):
        raise InvalidArgument("invalid printer config: config must be an object")
    reserved = sorted(set(config or {}) & {"printer_id", "confirm", "operator"})
    if reserved:
        raise InvalidArgument(
            f"invalid printer config: {', '.join(reserved)} belong to the tool arguments",
            hint="Pass printer_id and confirm as tool arguments; config carries save fields only.",
        )
    fields = dict(config or {})
    fields["printer_id"] = printer_id
    fields["confirm"] = confirm
    try:
        _PRINTER_SAVE_SIGNATURE.bind(rt, **fields)
    except TypeError as exc:
        raise InvalidArgument(
            f"invalid printer config: {exc}",
            hint="See printer(action='save') fields.",
        ) from exc
    return printer_save(rt, **fields)


def _refuse_open_slice(runtime: Runtime, record: dict[str, Any]) -> None:
    """Re-check the exact source mesh: allow_open at slice time must not reach a printer."""
    asset_id = str(record.get("asset_id") or "")
    if not asset_id:
        return
    source = record.get("source")
    if not isinstance(source, dict) or not source.get("stl_sha256"):
        raise InvalidArgument(
            "This slice has no source-mesh evidence; refusing to send it",
            details={"slice_id": record.get("slice_id")},
            hint="Slice again with slice(action='run') so the printer gets a verified source mesh.",
        )
    assets = AssetStore(runtime.workspace)
    revision = str(record.get("revision") or "")
    if not revision:
        revision = assets.latest_usable(assets.load(asset_id))
    if not revision:
        raise NotFound(
            f"Slice {record.get('slice_id')} has no source revision",
            hint="Slice again so the source mesh can be checked before sending.",
        )
    stl = assets.revision_dir(asset_id, revision) / "model.stl"
    if not stl.is_file():
        raise NotFound(
            f"Source mesh for slice {record.get('slice_id')} is missing: {stl}",
            hint="Rebuild the asset, then slice again before sending.",
        )
    actual = sha256_file(stl)
    expected = str(source["stl_sha256"])
    if actual != expected:
        raise InvalidArgument(
            "The source mesh changed after slicing; refusing to send stale G-code",
            details={
                "slice_id": record.get("slice_id"),
                "expected_sha256": expected,
                "actual_sha256": actual,
            },
            hint="Slice again from the current revision, then send the new slice_id.",
        )
    _require_printable(str(stl), allow_open=False, action="send", workspace=runtime.workspace)


def _prior_send(rt: Runtime, marker: dict[str, Any] | None) -> Any:
    try:
        return rt.store.load(str((marker or {}).get("job_id") or ""))
    except Print3DError:
        return None


def _duplicate_send(
    printer_id: str, slice_id: str, prior: Any, *, in_flight: bool
) -> dict[str, Any]:
    hint = (
        "This exact send is already in flight; "
        if in_flight
        else "This exact send was already submitted; "
    ) + f"{POLL_SUMMARY_HINT} Instead of sending again (job_id={prior.id!r})."
    return tool_payload(
        duplicate=True,
        job_id=prior.id,
        state=prior.state,
        printer_id=printer_id,
        slice_id=slice_id,
        hint=hint,
    )


def _send_impl(
    rt: Runtime,
    slice_id: str,
    printer_id: str,
    confirm: str,
    start: bool = True,
    flow_calibrate: bool = False,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Preflight one send and submit the upload/start job.

    ``force`` is the dashboard's explicit reprint: it skips the idempotency
    marker's "already submitted" answer so the same G-code can be sent again
    on purpose.  The per-printer lock and the model/slot checks always apply;
    the live printer-state preflight applies to direct upload/start adapters.

    For ``bambu_lan`` printers the upload/start pair is replaced by a Bambu
    Connect handoff: recent Bambu firmware refuses third-party direct start
    commands, so the sliced 3MF is handed to the official forwarding app
    instead.  Connect owns the printer's LAN session (and may hold its single
    MQTT slot), so the handoff deliberately skips the direct-MQTT state
    preflight — it is a local package-and-open-URL step, and Connect validates
    the printer when the user imports.  The lock and job semantics still apply.
    """
    adapter: Any = None
    submitted = False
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
                hint='Fix the model or target and call slice(action="run") again.',
            )
        gcode_name = (record.get("gcode") or {}).get("file")
        if not gcode_name:
            raise NotFound(
                f"Slice {slice_id} has no G-code recorded",
                hint='Slice again with slice(action="run").',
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
                f"Slice was made for {sliced_for!r} but printer {printer_id} is {entry.model!r}",
                hint="Slice with a target whose printer_model matches this printer.",
            )
        used = [int(item) for item in (record.get("metadata") or {}).get("toolheads", [])]
        resolved = record.get("effective_options") or record.get("options") or {}
        material = str(resolved.get("material") or "").upper()
        slots = list(entry.slots or [])
        slot_checks: list[dict[str, Any]] = []
        material_warnings: list[str] = []
        if slots:
            if used and max(used) >= len(slots):
                raise InvalidArgument(
                    f"G-code uses tool T{max(used)} but printer {printer_id} has "
                    f"{len(slots)} configured filament slot(s)",
                    details={"toolheads_used": used, "slots": len(slots)},
                    hint="Add the slot with printer(action='save', slots=[...]).",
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
                        "matches": not (slot_material and material) or slot_material == material,
                    }
                )
        else:
            if used and max(used) >= entry.toolheads:
                raise InvalidArgument(
                    f"G-code uses tool T{max(used)} but printer {printer_id} declares "
                    f"{entry.toolheads} toolhead(s)",
                    details={"toolheads_used": used, "configured": entry.toolheads},
                    hint=(
                        "Set the toolhead count with printer(action='save', toolheads=...), or "
                        "declare material slots with printer(action='save', slots=[...])."
                    ),
                )
            material_warnings.append(
                "printer has no filament-slot metadata; material/colour cannot be verified"
            )
        adapter = build_printer(entry, secrets=rt.secrets)
        via_connect = (entry.adapter or "").lower() == "bambu_lan"
        if via_connect and not bambu_connect.is_installed():
            raise AdapterUnavailable(
                f"Printer {printer_id} is a Bambu LAN printer; sending prints to it "
                "requires the Bambu Connect forwarding app",
                hint=(
                    "Recent Bambu firmware refuses third-party direct start commands; "
                    f"Bambu Connect is the official channel. Install it from {bambu_connect.WIKI_URL}, "
                    "launch it once and log in, then send again."
                ),
            )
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
            prior = _prior_send(rt, read_marker(rt.workspace, key))
            if (
                not force
                and prior is not None
                and prior.state in {"queued", "running", "succeeded"}
            ):
                return _duplicate_send(
                    printer_id,
                    slice_id,
                    prior,
                    in_flight=prior.state in {"queued", "running"},
                )
            raise
        try:
            # The Connect handoff never talks to the printer from Print3D:
            # Connect owns the LAN session and may hold the printer's single
            # MQTT slot, so a direct status() here would only race it - and the
            # TLS handshake can block for a long while when it does.  The
            # handoff is a local package-and-open-URL step; Connect validates
            # the printer when the user imports.  Other adapters keep the live
            # busy/ready preflight.
            state = None if via_connect else adapter.status()
            if state is not None and state.busy:
                raise InvalidArgument(
                    f"Printer {printer_id} is busy ({state.state})",
                    hint="Wait for it to finish, or call printer(action='cancel') first.",
                )
            if state is not None and not state.ready:
                raise InvalidArgument(
                    f"Printer {printer_id} is not ready ({state.state})",
                    hint=(
                        "Only online printers in idle/ready/standby/finished accept "
                        'a new job; check printer(action="status").'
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
                            "'SET_PRINT_PREFERENCES FLOW_CALIBRATE=1') in config.json as the "
                            "operator; tool calls cannot set this G-code."
                        ),
                    )
            marker = read_marker(rt.workspace, key)
            if marker:
                prior = _prior_send(rt, marker)
                if not force and prior is not None and prior.state in {"queued", "running", "succeeded"}:
                    return _duplicate_send(printer_id, slice_id, prior, in_flight=False)
                # The worker overwrites the marker once the new job exists; keeping
                # the old marker means a failed queue/force attempt cannot erase it.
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
                    # Skipped for the Connect handoff - Print3D holds no LAN
                    # session there (see the preflight note above).
                    current = None if via_connect else adapter.status()
                    if current is not None and current.busy:
                        raise InvalidArgument(
                            f"Printer {printer_id} became busy ({current.state}) "
                            "before the upload started",
                            hint="Wait for it to finish, then send again.",
                        )
                    if current is not None and not current.ready:
                        raise InvalidArgument(
                            f"Printer {printer_id} is not ready ({current.state}) "
                            "before the upload started",
                            hint='Check printer(action="status"), then send again.',
                        )
                    if sha256_file(gcode) != gcode_sha256:
                        raise InvalidArgument(
                            "The G-code changed after preflight; refusing to upload it",
                            hint="Slice again, then call send with the new slice_id.",
                        )
                    if flow_calibrate:
                        rt.store.set_progress(job_id, 0.1, message="enabling flow calibration")
                        adapter.set_flow_calibrate(True)
                    if via_connect:
                        # Fire-and-forget handoff: Connect (user logged in) owns
                        # the transfer; Print3D cannot observe the print itself.
                        rt.store.set_progress(job_id, 0.4, message="handing off to Bambu Connect")
                        archive = build_3mf(gcode.read_bytes(), name=remote_name)
                        target = store.directory(slice_id) / f"{slice_id}.gcode.3mf"
                        atomic_write_bytes(target, archive)
                        url = bambu_connect.handoff(target, name=remote_name)
                        return {
                            "printer_id": printer_id,
                            "slice_id": slice_id,
                            "filename": remote_name,
                            "started": bool(start),
                            "flow_calibrate": bool(flow_calibrate),
                            "transport": "bambu_connect",
                            "handoff_file": str(target),
                            "handoff_url": url,
                            "printer_state_before": state.to_dict() if state is not None else None,
                            "slot_checks": slot_checks,
                            "material_warnings": material_warnings,
                            "bytes": gcode.stat().st_size,
                            "sha256": gcode_sha256,
                            "idempotency_key": key,
                        }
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
                    try:
                        release(lock, token)
                    finally:
                        # The worker owns the adapter once the job is queued;
                        # close the client here so the pool is released even
                        # if the upload/start fails.
                        _close_adapter(adapter)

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
            return tool_payload(
                writes=True,
                job_id=job.id,
                printer_id=printer_id,
                slice_id=slice_id,
                filename=remote_name,
                started=bool(start),
                flow_calibrate=bool(flow_calibrate),
                printer_state=state.to_dict() if state is not None else None,
                slot_checks=slot_checks,
                material_warnings=material_warnings,
                hint=f"{POLL_SUMMARY_HINT} This job is the upload/start result (job_id={job.id!r}).",
            )
        finally:
            if not submitted:
                release(lock, token)
    except Print3DError as exc:
        return tool_error(exc)
    finally:
        # Failures before the job is queued never hand the adapter to the
        # worker, so this is the only chance to release its client.
        if adapter is not None and not submitted:
            _close_adapter(adapter)


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="send",
        description=(
            "Upload a slice's G-code and start the print (idle printer; model match enforced; flow_calibrate=True runs Moonraker calibration). confirm='PRINT <printer_id> <slice_id>'; async job."
        ),
    )
    def send(
        slice_id: str,
        printer_id: str,
        confirm: str,
        start: bool = True,
        flow_calibrate: bool = False,
    ) -> dict[str, Any]:
        return _send_impl(rt, slice_id, printer_id, confirm, start, flow_calibrate)

    @server.tool(
        name="printer",
        description=(
            "Printer: action=list|status|probe_slots (read-only), save, remove, cancel. save/remove/cancel confirm='SAVE PRINTER <id>'|'REMOVE PRINTER <id>'|'CANCEL PRINT <id>'; config={...}."
        ),
    )
    def printer(
        action: str = "list",
        printer_id: str = "",
        confirm: str = "",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return dispatch(
            rt,
            action,
            printer_id,
            confirm,
            config,
            tier=getattr(server, "_print3d_tier", "all"),
        )
