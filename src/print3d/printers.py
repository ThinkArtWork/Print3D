"""Printer adapters: status, upload, start and cancel.

Implemented adapters:

* ``moonraker`` - Klipper's documented HTTP API.
* ``octoprint`` - OctoPrint's documented REST API.
* ``bambu_lan``  - Bambu Lab LAN mode (MQTT/TLS + implicit FTPS + 3MF), see
  :mod:`print3d.bambu`.  The protocol is community documented and unit tested
  here, but not verified against real hardware yet.
* ``prusalink`` - Prusa's local HTTP API (HTTP Digest auth, v1 + legacy fallback).
* ``http``      - declarative adapter: endpoints, field paths and state names
  come from ``config.json`` so an unknown printer needs no code change.

No vendor code is bundled or linked.  Every write action goes through an
explicit ``confirm`` string in the MCP tools.
"""

from __future__ import annotations

import re as re
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from pathlib import Path as Path
from typing import TYPE_CHECKING as TYPE_CHECKING
from typing import Any
from urllib.parse import quote as quote

import httpx

from .config import PrinterSettings, Secrets
from .errors import AdapterUnavailable, AdapterUnknown
from .errors import InvalidArgument as InvalidArgument
from .printer_generic import HttpPrinter as HttpPrinter
from .printer_generic import validate_http_config as validate_http_config
from .printer_moonraker import MoonrakerPrinter as MoonrakerPrinter
from .printer_moonraker import slot_differences as slot_differences
from .printer_moonraker import slots_from_task_config as slots_from_task_config
from .printer_octoprint import OctoPrintPrinter as OctoPrintPrinter
from .printer_prusalink import PrusaLinkPrinter as PrusaLinkPrinter
from .printer_state import BUSY_STATES as BUSY_STATES
from .printer_state import DEFAULT_TIMEOUT_S as DEFAULT_TIMEOUT_S
from .printer_state import FLOW_CALIBRATION_KEYS as FLOW_CALIBRATION_KEYS
from .printer_state import MAX_FILAMENT_SLOTS as MAX_FILAMENT_SLOTS
from .printer_state import PRINTER_ADAPTERS as PRINTER_ADAPTERS
from .printer_state import PRINTER_ID_RE as PRINTER_ID_RE
from .printer_state import READY_STATES as READY_STATES
from .printer_state import SLOT_COLOR_RE as SLOT_COLOR_RE
from .printer_state import PrinterState as PrinterState
from .printer_state import normalise_flow_calibration as normalise_flow_calibration
from .printer_state import normalise_slots as normalise_slots
from .printer_state import validate_printer_id as validate_printer_id

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .registry import Registry


_PRINTER_CLASSES: dict[str, type[Any]] = {
    "moonraker": MoonrakerPrinter,
    "octoprint": OctoPrintPrinter,
    "prusalink": PrusaLinkPrinter,
}


def printer_credential_role(printer: PrinterSettings) -> str | None:
    """The printer-only credential role used by *printer*'s adapter.

    Credentials live only in the printer namespace: the env var
    ``PRINT3D_PRINTER_<ID>_<ROLE>`` (id upper-cased, non-alphanumerics to ``_``)
    or ``secrets.json``'s ``printers.<id>.<role>``.  They never fall back to
    provider keys or ``<NAME>_API_KEY`` env vars.
    """
    adapter = (printer.adapter or "").lower()
    if adapter == "bambu_lan":
        return "access_code"
    if adapter == "prusalink":
        return "password"
    if adapter == "http":
        http = printer.http if isinstance(printer.http, dict) else {}
        auth = http.get("auth") if isinstance(http.get("auth"), dict) else {}
        auth_kind = str(auth.get("type") or "none").strip().lower()
        if auth_kind in {"basic", "digest"}:
            return "password"
    if adapter in PRINTER_ADAPTERS:
        return "api_key"
    return None


def build_printer(
    printer: PrinterSettings,
    *,
    secrets: Secrets,
    transport: httpx.BaseTransport | None = None,
) -> Any:
    """Instantiate the adapter for one configured printer."""
    adapter = (printer.adapter or "").lower()
    if adapter not in PRINTER_ADAPTERS:
        raise AdapterUnknown(
            f"Unknown printer adapter: {printer.adapter}",
            hint=f"Supported adapters: {', '.join(PRINTER_ADAPTERS)}",
        )
    if not printer.enabled:
        raise AdapterUnavailable(f"Printer {printer.id} is disabled")
    if adapter == "bambu_lan":
        from .bambu import BambuLanPrinter, parse_host

        code = secrets.printer_secret(printer.id, "access_code")
        if not code:
            raise AdapterUnavailable(
                f"Printer {printer.id} has no LAN access code",
                hint=(
                    "Set PRINT3D_PRINTER_<ID>_ACCESS_CODE (id upper-cased) or add "
                    f"secrets.json {{\"printers\": {{\"{printer.id}\": {{\"access_code\": \"...\"}}}}}}. "
                    "Legacy access_code_env/api_key_env fields are ignored."
                ),
            )
        return BambuLanPrinter(
            printer.id,
            host=parse_host(printer.base_url or ""),
            serial=printer.serial or "",
            access_code=code,
            timeout_s=printer.timeout_s,
            tls_ca_file=printer.tls_ca_file,
            tls_insecure=printer.tls_insecure,
        )
    endpoints: dict[str, Any] = {
        "base_url": printer.base_url or "",
        "timeout_s": printer.timeout_s,
        "transport": transport,
    }
    if adapter == "http":
        http = printer.http if isinstance(printer.http, dict) else {}
        auth = http.get("auth") if isinstance(http.get("auth"), dict) else {}
        auth_kind = str(auth.get("type") or "none").strip().lower()
        key = secrets.printer_secret(printer.id, "api_key")
        password = None
        if auth_kind in {"basic", "digest"}:
            password = secrets.printer_secret(printer.id, "password")
        options: dict[str, Any] = {
            "http": printer.http,
            "api_key": key,
            "username": printer.username,
            **endpoints,
        }
        if password is not None:
            # Keep the constructor default (None) when no password is configured;
            # an empty string would change the request shape of all adapters.
            options["password"] = password
        return HttpPrinter(printer.id, **options)
    if adapter == "prusalink":
        password = secrets.printer_secret(printer.id, "password")
        return PrusaLinkPrinter(
            printer.id,
            username=printer.username or "maker",
            password=password,
            storage=printer.storage,
            **endpoints,
        )
    key = secrets.printer_secret(printer.id, "api_key")
    return _PRINTER_CLASSES[adapter](
        printer.id,
        api_key=key,
        flow_calibration=printer.flow_calibration,
        plate_keys=printer.plate_keys,
        **endpoints,
    )


def register_adapters(registry: Registry) -> None:
    """Populate the ``printer`` kind of *registry* with the built-in adapters."""
    for name in PRINTER_ADAPTERS:
        registry.register("printer", name, _adapter_factory(name), replace=True)


def _adapter_factory(name: str) -> Any:
    """Bind one adapter name to :func:`build_printer`; config stays the source of truth."""

    def build(
        printer: PrinterSettings,
        *,
        secrets: Secrets,
        transport: httpx.BaseTransport | None = None,
    ) -> Any:
        configured = (printer.adapter or "").lower()
        if configured != name:
            raise AdapterUnknown(
                f"printer {printer.id} is configured with adapter {configured!r}",
                hint=f"Create {printer.id} through its configured adapter ({configured!r}).",
                details={"printer": printer.id, "adapter": configured, "requested": name},
            )
        return build_printer(printer, secrets=secrets, transport=transport)

    return build
