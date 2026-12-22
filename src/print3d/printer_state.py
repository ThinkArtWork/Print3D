from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .errors import InvalidArgument

PRINTER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
PRINTER_ADAPTERS = ("moonraker", "octoprint", "bambu_lan", "prusalink", "http")
DEFAULT_TIMEOUT_S = 30.0

#: States in which a printer must not receive a new job.
BUSY_STATES = {
    "printing",
    "paused",
    "pausing",
    "resuming",
    "cancelling",
    "starting",
    "busy",
    "sending",
}

#: States that are safe to receive a new upload/print.  Anything else (unknown,
#: error, offline, preparing, calibrating, ...) is refused: an unrecognised
#: state is not the same as an idle printer.
READY_STATES = {
    "idle",
    "ready",
    "standby",
    "operational",
    "complete",
    "completed",
    "finished",
}


@dataclass
class PrinterState:
    """Normalised printer state shared by every adapter."""

    online: bool
    state: str
    detail: str | None = None
    filename: str | None = None
    progress: float | None = None
    bed_temp: float | None = None
    nozzle_temp: float | None = None
    build_plate: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def busy(self) -> bool:
        return self.state.lower() in BUSY_STATES

    @property
    def ready(self) -> bool:
        """Whether a new upload/print is safe: online and in a known-ready state."""

        return self.online and self.state.lower() in READY_STATES

    def to_dict(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "state": self.state,
            "busy": self.busy,
            "ready": self.ready,
            "detail": self.detail,
            "filename": self.filename,
            "progress": None if self.progress is None else round(self.progress, 4),
            "bed_temp": self.bed_temp,
            "nozzle_temp": self.nozzle_temp,
        }


SLOT_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

#: Upper bound for the per-printer filament table (single-nozzle AMS machines cap
#: out well below this; a machine with more heads is not a 3D printer).
MAX_FILAMENT_SLOTS = 16


def normalise_slots(slots: list[dict[str, Any]] | None, *, toolheads: int) -> list[dict[str, Any]]:
    """Validate the per-slot material/colour table for a printer."""
    out: list[dict[str, Any]] = []
    for index, raw in enumerate(slots or []):
        if not isinstance(raw, dict):
            raise InvalidArgument(f"slots[{index}] must be an object")
        material = str(raw.get("material") or "").strip().upper()
        color = str(raw.get("color") or "").strip()
        name = str(raw.get("name") or "").strip()
        if color and not SLOT_COLOR_RE.match(color):
            raise InvalidArgument(
                f"slots[{index}].color must look like #RRGGBB",
                details={"value": color},
            )
        toolhead = raw.get("toolhead")
        if toolhead is not None:
            try:
                toolhead = int(toolhead)
            except (TypeError, ValueError):
                raise InvalidArgument(f"slots[{index}].toolhead must be an integer") from None
            if not 0 <= toolhead < toolheads:
                raise InvalidArgument(
                    f"slots[{index}].toolhead must be between 0 and {toolheads - 1}"
                )
        item: dict[str, Any] = {}
        if material:
            item["material"] = material
        if color:
            item["color"] = color.upper()
        if name:
            item["name"] = name
        if toolhead is not None:
            item["toolhead"] = toolhead
        out.append(item)
    if len(out) > MAX_FILAMENT_SLOTS:
        raise InvalidArgument(f"at most {MAX_FILAMENT_SLOTS} filament slots are supported")
    return out


FLOW_CALIBRATION_KEYS = (
    "enable_gcode",
    "disable_gcode",
    "factors_url",
    "factors_key",
    "extruder_keys",
    "trim_unused_tools",
    "tool_macros",
)


def normalise_flow_calibration(
    value: dict[str, Any] | None, *, allow_gcode: bool = True
) -> dict[str, Any]:
    """Validate the optional vendor flow-calibration block.

    ``allow_gcode=False`` is used for tool input: calibration G-code can only
    come from operator-edited config.json, never from printer(action="save").
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise InvalidArgument("flow_calibration must be an object")
    out: dict[str, Any] = {}
    for key in FLOW_CALIBRATION_KEYS:
        raw = value.get(key)
        if raw in (None, ""):
            continue
        if key in {"enable_gcode", "disable_gcode"} and not allow_gcode:
            raise InvalidArgument(
                f"flow_calibration.{key} is operator-only and cannot be set through printer(action='save')",
                hint=(
                    "Ask the operator to edit printers[].flow_calibration in config.json "
                    "directly; tool calls cannot set calibration G-code."
                ),
            )
        if key in {"extruder_keys", "tool_macros"}:
            if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
                raise InvalidArgument(f"flow_calibration.{key} must be a list of strings")
            out[key] = [item.strip() for item in raw if item.strip()]
        elif key == "trim_unused_tools":
            if not isinstance(raw, bool):
                raise InvalidArgument("flow_calibration.trim_unused_tools must be a boolean")
            out[key] = raw
        else:
            if not isinstance(raw, str):
                raise InvalidArgument(f"flow_calibration.{key} must be a string")
            out[key] = raw.strip()
    unknown = set(value) - set(FLOW_CALIBRATION_KEYS)
    if unknown:
        raise InvalidArgument(
            f"Unknown flow_calibration key(s): {', '.join(sorted(unknown))}",
            hint=f"Known keys: {', '.join(FLOW_CALIBRATION_KEYS)}",
        )
    return out


def validate_printer_id(value: str) -> str:
    if not isinstance(value, str) or not PRINTER_ID_RE.fullmatch(value):
        raise InvalidArgument(
            f"Invalid printer id: {value!r}",
            hint="Use 1-32 letters, digits, '-' or '_' (for example 'u1').",
        )
    return value
