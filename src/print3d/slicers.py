"""Slicer adapters.

Print3D never links against a slicer: it runs the vendor CLI as an external
process (OrcaSlicer and its forks are GPL software).  This module owns the
command line, the profile handling and the G-code inspection.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import processes
from .cad import clean_env
from .config import TargetSettings
from .errors import AdapterUnavailable, ConfigError, InvalidArgument, NotFound
from .gcode import parse_gcode, trim_unused_tool_macros
from .mesh import mesh_stats
from .preview import load_stl
from .workspace import Workspace, atomic_write_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .registry import Registry

_VERSION_RE = re.compile(
    r"(OrcaSlicer|Snapmaker[_ ]Orca|BambuStudio|PrusaSlicer)[-_ ]?v?(\d+(?:\.\d+)+)"
)

DEFAULT_TIMEOUT_S = 900.0
MAX_OUTPUT_CHARS = 6000
SLICE_ID_RE = re.compile(r"^s_[A-Za-z0-9_]{6,64}$")
STATISTICS_RE = re.compile(r".*\.statistics\.json$")

#: POSIX install locations, in priority order.  Config always wins.
SLICER_CANDIDATES = (
    "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
    "~/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
    "/Applications/Snapmaker Orca.app/Contents/MacOS/Snapmaker_Orca",
    "~/Applications/Snapmaker Orca.app/Contents/MacOS/Snapmaker_Orca",
    "/usr/local/bin/orca-slicer",
    "/opt/homebrew/bin/orca-slicer",
)

#: Executable names searched on ``PATH``; Windows needs the ``.exe`` suffix for
#: ``shutil.which`` to match, so both spellings are listed.
SLICER_PROGRAM_NAMES = (
    "orca-slicer",
    "orca-slicer.exe",
    "OrcaSlicer",
    "OrcaSlicer.exe",
    "snapmaker-orca",
    "snapmaker-orca.exe",
    "Snapmaker_Orca.exe",
)

#: Per-adapter install locations and executable names.
ADAPTER_CANDIDATES: dict[str, tuple[str, ...]] = {
    "orca": SLICER_CANDIDATES,
    "prusaslicer": (
        "/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
        "~/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
        "/usr/local/bin/prusa-slicer",
        "/opt/homebrew/bin/prusa-slicer",
    ),
    "bambustudio": (
        "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
        "~/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
        "/usr/local/bin/bambu-studio",
        "/opt/homebrew/bin/bambu-studio",
    ),
}
ADAPTER_PROGRAM_NAMES: dict[str, tuple[str, ...]] = {
    "orca": SLICER_PROGRAM_NAMES,
    "prusaslicer": ("prusa-slicer", "prusa-slicer.exe", "PrusaSlicer", "PrusaSlicer.exe"),
    "bambustudio": ("bambu-studio", "bambu-studio.exe", "BambuStudio", "BambuStudio.exe"),
}

#: Registered backend names (``slicer/<name>``).
SLICER_ADAPTERS: tuple[str, ...] = ("orca", "prusaslicer", "bambustudio")


#: Spellings people write in ``config.json``: ``slicer`` was informational before
#: the registry existed (the binary always came from ``slicer_path``).
_SLICER_ALIASES = {
    "orca": "orca",
    "orcaslicer": "orca",
    "orca_slicer": "orca",
    "snapmaker_orca": "orca",
    "snapmakerorca": "orca",
    "prusa": "prusaslicer",
    "prusaslicer": "prusaslicer",
    "prusa_slicer": "prusaslicer",
    "bambu": "bambustudio",
    "bambustudio": "bambustudio",
    "bambu_studio": "bambustudio",
    "bambu-studio": "bambustudio",
}


def normalise_slicer(name: str | None) -> str:
    """Map a configured slicer name onto a registered adapter name.

    Unknown names are returned lower-cased so an error can quote them back.
    """
    key = "_".join((name or "").strip().lower().replace("-", " ").split()) or "orca"
    return _SLICER_ALIASES.get(key, key)


#: Nozzle / bed temperature pairs used when the caller names a material but
#: does not override temperatures.  Values are conservative Orca defaults.
MATERIAL_TEMPS: dict[str, tuple[int, int]] = {
    "PLA": (210, 60),
    "PLA+": (215, 60),
    "PETG": (240, 80),
    "ABS": (260, 100),
    "ASA": (260, 100),
    "TPU": (225, 45),
    "PC": (270, 110),
    "PA": (260, 70),
    "NYLON": (260, 70),
}

INFILL_PATTERNS = frozenset(
    {
        "grid",
        "gyroid",
        "honeycomb",
        "cubic",
        "concentric",
        "triangle",
        "line",
        "rectilinear",
        "zigzag",
        "crosshatch",
        "lightning",
        "adaptivecubic",
        "supportcubic",
    }
)

#: OrcaSlicer's ``curr_bed_type`` selects which filament temperature key is
#: used.  ``key`` is the filament setting that must hold the bed temperature
#: for that plate; ``adjust`` is a material-independent correction.
BUILD_PLATES: dict[str, dict[str, object]] = {
    "textured_pei": {
        "label": "Textured PEI Plate",
        "key": "textured_plate_temp",
        "adjust": 0,
    },
    "smooth_pei": {
        "label": "High Temp Plate",
        "key": "hot_plate_temp",
        "adjust": 0,
    },
    "cool_plate": {"label": "Cool Plate", "key": "cool_plate_temp", "adjust": -15},
    "engineering_plate": {
        "label": "Engineering Plate",
        "key": "eng_plate_temp",
        "adjust": 10,
    },
    "supertack": {
        "label": "Supertack Plate",
        "key": "supertack_plate_temp",
        "adjust": -5,
    },
    "textured_cool": {
        "label": "Textured Cool Plate",
        "key": "textured_cool_plate_temp",
        "adjust": -15,
    },
}

BUILD_PLATE_ALIASES = {
    "pei": "textured_pei",
    "textured": "textured_pei",
    "textured_pei": "textured_pei",
    "smooth": "smooth_pei",
    "smooth_pei": "smooth_pei",
    "hot": "smooth_pei",
    "cool": "cool_plate",
    "cool_plate": "cool_plate",
    "engineering": "engineering_plate",
    "engineering_plate": "engineering_plate",
    "eng": "engineering_plate",
    "supertack": "supertack",
    "textured_cool": "textured_cool",
}


def normalise_build_plate(value: str) -> str:
    """Map a user-facing plate name to the canonical id ('' means unknown)."""
    text = (value or "").strip().lower().replace(" ", "_").replace("-", "_")
    if not text:
        return ""
    if text in BUILD_PLATES:
        return text
    if text in BUILD_PLATE_ALIASES:
        return BUILD_PLATE_ALIASES[text]
    known = ", ".join(sorted(BUILD_PLATES))
    raise InvalidArgument(f"Unknown build plate: {value!r}", hint=f"Known plates: {known}.")


#: strength preset -> (walls, top shells, bottom shells)
STRENGTH_PRESETS: dict[str, tuple[int, int, int]] = {
    "light": (2, 3, 2),
    "normal": (3, 4, 3),
    "strong": (4, 5, 4),
}


@dataclass(slots=True)
class SliceOptions:
    """User-facing process/material choices for one slice.

    ``None`` means "keep the preset value"; the server converts omitted MCP
    arguments to ``None``.  Material implies conservative nozzle/bed
    temperatures, which can still be overridden explicitly.
    """

    material: str = ""
    layer_height: float | None = None
    infill: str = ""
    infill_density: float | None = None
    walls: int | None = None
    top_shells: int | None = None
    bottom_shells: int | None = None
    strength: str = ""
    bed_temp: int | None = None
    nozzle_temp: int | None = None
    toolhead: int = 0
    build_plate: str = ""
    flow_ratio: float | None = None
    pressure_advance: float | None = None
    line_width: float | None = None
    outer_wall_line_width: float | None = None
    inner_wall_line_width: float | None = None
    top_surface_line_width: float | None = None
    arc_fitting: bool = False
    fan_speed: int | None = None
    aux_fan_speed: int | None = None
    fan_first_layers: int | None = None

    def resolved(self) -> dict[str, Any]:
        material = self.material.strip().upper()
        plate = normalise_build_plate(self.build_plate)
        nozzle = self.nozzle_temp
        bed = self.bed_temp
        if material:
            pair = MATERIAL_TEMPS.get(material)
            if pair is None and nozzle is None and bed is None:
                raise InvalidArgument(
                    f"Unknown material: {material}",
                    hint=(
                        "Use one of "
                        + ", ".join(sorted(MATERIAL_TEMPS))
                        + ", or pass nozzle_temp/bed_temp explicitly."
                    ),
                )
            if pair is not None:
                nozzle = nozzle if nozzle is not None else pair[0]
                bed = bed if bed is not None else pair[1]
                if plate and self.bed_temp is None:
                    bed = max(0, bed + int(BUILD_PLATES[plate]["adjust"]))
        if nozzle is not None and not 150 <= int(nozzle) <= 350:
            raise InvalidArgument("nozzle_temp must be between 150 and 350 °C")
        if bed is not None and not 0 <= int(bed) <= 150:
            raise InvalidArgument("bed_temp must be between 0 and 150 °C")

        layer = self.layer_height
        if layer is not None and not 0.05 <= float(layer) <= 1.0:
            raise InvalidArgument("layer_height must be between 0.05 and 1.0 mm")
        density = self.infill_density
        if density is not None and not 0 <= float(density) <= 100:
            raise InvalidArgument("infill_density must be between 0 and 100 percent")
        infill = self.infill.strip().lower()
        if infill and infill not in INFILL_PATTERNS:
            raise InvalidArgument(
                f"Unknown infill pattern: {infill}",
                hint="Use one of " + ", ".join(sorted(INFILL_PATTERNS)) + ".",
            )

        strength = self.strength.strip().lower()
        walls = self.walls
        top = self.top_shells
        bottom = self.bottom_shells
        if strength:
            preset = STRENGTH_PRESETS.get(strength)
            if preset is None:
                raise InvalidArgument(
                    f"Unknown strength: {strength}",
                    hint="Use light, normal or strong, or pass walls/top_shells/bottom_shells.",
                )
            walls = walls if walls is not None else preset[0]
            top = top if top is not None else preset[1]
            bottom = bottom if bottom is not None else preset[2]
        if walls is not None and not 1 <= int(walls) <= 10:
            raise InvalidArgument("walls must be between 1 and 10")
        if top is not None and not 1 <= int(top) <= 20:
            raise InvalidArgument("top_shells must be between 1 and 20")
        if bottom is not None and not 1 <= int(bottom) <= 20:
            raise InvalidArgument("bottom_shells must be between 1 and 20")
        flow_ratio = self.flow_ratio
        if flow_ratio is not None and not 0.5 <= float(flow_ratio) <= 1.5:
            raise InvalidArgument("flow_ratio must be between 0.5 and 1.5")
        pressure_advance = self.pressure_advance
        if pressure_advance is not None and not 0.0 <= float(pressure_advance) <= 0.2:
            raise InvalidArgument("pressure_advance must be between 0 and 0.2")
        widths = {
            "line_width": self.line_width,
            "outer_wall_line_width": self.outer_wall_line_width,
            "inner_wall_line_width": self.inner_wall_line_width,
            "top_surface_line_width": self.top_surface_line_width,
        }
        for name, value in widths.items():
            if value is not None and not 0.2 <= float(value) <= 1.0:
                raise InvalidArgument(f"{name} must be between 0.2 and 1.0 mm")
        for name, value in (("fan_speed", self.fan_speed), ("aux_fan_speed", self.aux_fan_speed)):
            if value is not None and not 0 <= int(value) <= 100:
                raise InvalidArgument(f"{name} must be between 0 and 100 percent")
        if self.fan_first_layers is not None and not 0 <= int(self.fan_first_layers) <= 10:
            raise InvalidArgument("fan_first_layers must be between 0 and 10")
        if not 0 <= int(self.toolhead) <= 8:
            raise InvalidArgument("toolhead must be between 0 and 8")

        return {
            "material": material or None,
            "layer_height": float(layer) if layer is not None else None,
            "infill": infill or None,
            "infill_density": float(density) if density is not None else None,
            "walls": int(walls) if walls is not None else None,
            "top_shells": int(top) if top is not None else None,
            "bottom_shells": int(bottom) if bottom is not None else None,
            "strength": strength or None,
            "bed_temp": int(bed) if bed is not None else None,
            "nozzle_temp": int(nozzle) if nozzle is not None else None,
            "toolhead": int(self.toolhead),
            "build_plate": plate or None,
            "flow_ratio": float(flow_ratio) if flow_ratio is not None else None,
            "pressure_advance": (float(pressure_advance) if pressure_advance is not None else None),
            **{
                name: (round(float(value), 3) if value is not None else None)
                for name, value in widths.items()
            },
            "arc_fitting": bool(self.arc_fitting),
            "fan_speed": int(self.fan_speed) if self.fan_speed is not None else None,
            "aux_fan_speed": int(self.aux_fan_speed) if self.aux_fan_speed is not None else None,
            "fan_first_layers": (
                int(self.fan_first_layers) if self.fan_first_layers is not None else None
            ),
        }

    def process_overrides(self) -> dict[str, str]:
        data = self.resolved()
        overrides: dict[str, str] = {}
        if data["layer_height"] is not None:
            overrides["layer_height"] = f"{data['layer_height']:g}"
        if data["infill"]:
            overrides["sparse_infill_pattern"] = data["infill"]
        if data["infill_density"] is not None:
            overrides["sparse_infill_density"] = f"{int(data['infill_density'])}%"
        if data["walls"] is not None:
            overrides["wall_loops"] = str(data["walls"])
        if data["top_shells"] is not None:
            overrides["top_shell_layers"] = str(data["top_shells"])
        if data["bottom_shells"] is not None:
            overrides["bottom_shell_layers"] = str(data["bottom_shells"])
        if data["build_plate"]:
            overrides["curr_bed_type"] = BUILD_PLATES[data["build_plate"]]["label"]
        for name in (
            "line_width",
            "outer_wall_line_width",
            "inner_wall_line_width",
            "top_surface_line_width",
        ):
            if data.get(name) is not None:
                overrides[name] = f"{data[name]:g}"
        if data.get("arc_fitting"):
            overrides["enable_arc_fitting"] = "1"
        return overrides

    def filament_overrides(self) -> dict[str, str]:
        data = self.resolved()
        overrides: dict[str, str] = {}
        if data["material"]:
            overrides["filament_type"] = data["material"]
        if data["nozzle_temp"] is not None:
            nozzle = str(data["nozzle_temp"])
            # OrcaSlicer reads the nozzle_temperature_* keys; the Bambu-style
            # temperature keys are kept for forks that still use them.
            overrides.update(
                {
                    "nozzle_temperature": nozzle,
                    "nozzle_temperature_initial_layer": nozzle,
                    "temperature": nozzle,
                    "first_layer_temperature": nozzle,
                }
            )
        if data["flow_ratio"] is not None:
            overrides["filament_flow_ratio"] = f"{data['flow_ratio']:.3f}".rstrip("0").rstrip(".")
        if data["pressure_advance"] is not None:
            overrides["enable_pressure_advance"] = "1"
            overrides["pressure_advance"] = f"{data['pressure_advance']:.4f}".rstrip("0").rstrip(
                "."
            )
        if data["bed_temp"] is not None:
            bed = str(data["bed_temp"])
            overrides.update(
                {
                    "bed_temperature": bed,
                    "first_layer_bed_temperature": bed,
                }
            )
            if data["build_plate"]:
                key = str(BUILD_PLATES[data["build_plate"]]["key"])
                overrides[key] = bed
                overrides[f"{key}_initial_layer"] = bed
            else:
                for plate in (
                    "hot_plate",
                    "textured_plate",
                    "cool_plate",
                    "eng_plate",
                    "supertack_plate",
                    "graphic_effect_plate",
                ):
                    overrides[f"{plate}_temp"] = bed
                    overrides[f"{plate}_temp_initial_layer"] = bed
        if data.get("fan_speed") is not None:
            overrides["fan_max_speed"] = str(data["fan_speed"])
            overrides["fan_min_speed"] = str(data["fan_speed"])
        if data.get("aux_fan_speed") is not None:
            overrides["additional_cooling_fan_speed"] = str(data["aux_fan_speed"])
        if data.get("fan_first_layers") is not None:
            overrides["close_fan_the_first_x_layers"] = str(data["fan_first_layers"])
        return overrides


def new_slice_id() -> str:
    """Return a fresh slice id such as ``s_20261114T083000Z_ab12cd``."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return f"s_{stamp}_{os.urandom(3).hex()}"


def validate_slice_id(value: str) -> str:
    text = (value or "").strip()
    if not SLICE_ID_RE.match(text):
        raise InvalidArgument(
            f"Invalid slice id: {value!r}",
            hint="Slice ids look like s_20261114T083000Z_ab12cd; use slice_inspect.",
        )
    return text


def windows_slicer_candidates(adapter: str = "orca") -> tuple[Path, ...]:
    """Vendor install locations on Windows for the requested adapter."""

    roots: list[Path] = []
    for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        raw = os.environ.get(env_name)
        if not raw:
            continue
        base = Path(raw)
        if env_name == "LOCALAPPDATA":
            base = base / "Programs"
        if adapter == "prusaslicer":
            folders = (
                ("PrusaSlicer", "prusa-slicer-console.exe"),
                ("PrusaSlicer", "prusa-slicer.exe"),
                ("PrusaSlicer", "PrusaSlicer.exe"),
            )
        elif adapter == "bambustudio":
            folders = (
                ("Bambu Studio", "bambu-studio.exe"),
                ("BambuStudio", "bambu-studio.exe"),
            )
        else:
            folders = (
                ("OrcaSlicer", "orca-slicer.exe"),
                ("OrcaSlicer", "OrcaSlicer.exe"),
                ("Snapmaker Orca", "Snapmaker_Orca.exe"),
                ("Snapmaker_Orca", "Snapmaker_Orca.exe"),
                ("OrcaSlicer", os.path.join("bin", "orca-slicer.exe")),
            )
        for folder, exe in folders:
            roots.append(base / folder / exe)
    return tuple(roots)


def slicer_candidates(adapter: str = "orca") -> tuple[Path, ...]:
    """Every install path worth probing for ``adapter`` on this platform."""

    adapter = normalise_slicer(adapter)
    if processes.IS_WINDOWS:
        return windows_slicer_candidates(adapter)
    return tuple(Path(item).expanduser() for item in ADAPTER_CANDIDATES.get(adapter, ()))


def find_slicer(explicit: str | None = None, *, adapter: str = "orca") -> Path | None:
    """Locate the slicer binary: explicit config first, then known paths."""

    adapter = normalise_slicer(adapter)
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise InvalidArgument(
                f"Slicer not found: {path}",
                hint=f"Set targets.<name>.slicer_path to the {adapter} binary.",
            )
        return path

    for path in slicer_candidates(adapter):
        if path.is_file():
            return path

    for name in ADAPTER_PROGRAM_NAMES.get(adapter, ()):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def install_hint(adapter: str = "orca") -> str:
    """Where to get a slicer, worded for this platform and adapter."""

    adapter = normalise_slicer(adapter)
    if adapter == "prusaslicer":
        if processes.IS_WINDOWS:
            return (
                "Install PrusaSlicer, or set targets.<name>.slicer_path to "
                '"C:\\Program Files\\Prusa3D\\PrusaSlicer\\prusa-slicer-console.exe".'
            )
        return (
            "Install PrusaSlicer into /Applications, or set "
            "targets.<name>.slicer_path to the prusa-slicer binary."
        )
    if adapter == "bambustudio":
        if processes.IS_WINDOWS:
            return (
                "Install Bambu Studio, or set targets.<name>.slicer_path to "
                '"C:\\Program Files\\Bambu Studio\\bambu-studio.exe".'
            )
        return (
            "Install Bambu Studio into /Applications, or set "
            "targets.<name>.slicer_path to the bambu-studio binary."
        )
    if processes.IS_WINDOWS:
        return (
            "Install OrcaSlicer, or set targets.<name>.slicer_path to "
            '"C:\\\\Program Files\\\\OrcaSlicer\\\\orca-slicer.exe".'
        )
    return (
        "Install OrcaSlicer into /Applications, or set "
        "targets.<name>.slicer_path to the binary."
    )


@dataclass(slots=True)
class SlicerInfo:
    found: bool
    path: str | None = None
    version: str | None = None
    supports_statistics: bool = False
    supports_datadir: bool = False
    #: ``False`` when ``--help`` printed nothing, so the flag list is unverified.
    help_text_verified: bool = True
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "found": self.found,
            "path": self.path,
            "version": self.version,
            "supports_statistics": self.supports_statistics,
            "supports_datadir": self.supports_datadir,
            "help_text_verified": self.help_text_verified,
            "problems": list(self.problems),
            "warnings": list(self.warnings),
        }


def probe_slicer(path: Path | str | None, *, adapter: str = "orca") -> SlicerInfo:
    """Run ``--help`` and learn the version and supported flags.

    Silence is not failure.  OrcaSlicer on Windows can exit successfully without
    printing any help text; treating that as "not usable" would disable slicing on
    a working install, so the adapter records that the flags were unverified and
    leaves the final verdict to a real slice.
    """
    if path is None:
        return SlicerInfo(found=False, problems=["no slicer binary found"])

    binary = Path(path).expanduser()
    if not binary.is_file():
        return SlicerInfo(found=False, path=str(binary), problems=["binary does not exist"])

    try:
        proc = processes.run_capture(
            [str(binary), "--help"],
            timeout=30,
            env=clean_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return SlicerInfo(found=False, path=str(binary), problems=[f"--help failed: {exc}"])

    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if not text.strip():
        return SlicerInfo(
            found=True,
            path=str(binary),
            help_text_verified=False,
            warnings=[
                "--help produced no output, so the CLI flags could not be verified; "
                "run one real slice to confirm the adapter works."
            ],
        )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    version = None
    for line in lines:
        match = _VERSION_RE.search(line)
        if match:
            version = match.group(0)
            break
    if version is None and lines:
        version = lines[0]

    adapter = normalise_slicer(adapter)
    supports_statistics = "--export-statistics" in text
    supports_datadir = "--datadir" in text
    problems: list[str] = []
    if adapter == "prusaslicer":
        if "--load" not in text:
            problems.append("CLI does not advertise --load")
        if "--export-gcode" not in text and "--gcode" not in text:
            problems.append("CLI does not advertise --export-gcode")
    else:
        if "--load-settings" not in text:
            problems.append("CLI does not advertise --load-settings")
        if "--slice" not in text:
            problems.append("CLI does not advertise --slice")
    return SlicerInfo(
        found=True,
        path=str(binary),
        version=version,
        supports_statistics=supports_statistics,
        supports_datadir=supports_datadir,
        problems=problems,
    )


@dataclass(frozen=True)
class SlicerAdapter:
    """One slicer backend, built through ``registry.create('slicer', name)``."""

    name: str

    def find(self, explicit: str | None = None) -> Path | None:
        return find_slicer(explicit, adapter=self.name)

    def probe(self, path: Path | str | None) -> SlicerInfo:
        return probe_slicer(path, adapter=self.name)

    def slice(
        self,
        stl: Path,
        target: TargetSettings,
        workdir: Path,
        **kwargs: Any,
    ) -> SliceResult:
        return slice_stl(stl, target, workdir, adapter=self.name, **kwargs)


def register_adapters(registry: Registry) -> None:
    """Populate the ``slicer`` kind of *registry* with the built-in backends."""
    for name in SLICER_ADAPTERS:
        registry.register("slicer", name, lambda _name=name: SlicerAdapter(_name), replace=True)


def _profile_path(raw: str | Path, label: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_file():
        raise ConfigError(
            f"Target {label} preset not found: {path}",
            hint="Point targets.<name>.<machine|process|filament> at an OrcaSlicer preset JSON.",
        )
    return path


def resolve_profiles(target: TargetSettings) -> tuple[Path, Path, list[Path]]:
    """Return the machine, process and filament preset files for a target."""
    if not target.machine or not target.process:
        raise ConfigError(
            f"Target {target.printer_model!r} is missing machine/process profiles",
            hint="Set targets.<name>.machine and targets.<name>.process in config.json.",
        )
    machine = _profile_path(target.machine, "machine")
    process = _profile_path(target.process, "process")
    raw_filaments = target.filament if isinstance(target.filament, list) else [target.filament]
    filaments = [_profile_path(item, "filament") for item in raw_filaments if item]
    if not filaments:
        raise ConfigError(
            f"Target {target.printer_model!r} has no filament preset",
            hint="Set targets.<name>.filament to one or more preset files.",
        )
    return machine, process, filaments


def _vendor_root(machine: Path) -> tuple[Path, Path]:
    """Return ``.../system/<Vendor>`` and its ``<Vendor>.json`` bundle."""
    vendor_dir = machine.parent.parent
    bundle = vendor_dir.parent / f"{vendor_dir.name}.json"
    if not bundle.is_file():
        raise ConfigError(
            f"Vendor bundle not found for {machine.name}: {bundle}",
            hint="Keep presets inside OrcaSlicer's system/<Vendor>/ tree.",
        )
    return vendor_dir, bundle


def _coerce_override(value: Any) -> Any:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return value


@dataclass(slots=True)
class PreparedProfiles:
    machine: Path
    process: Path
    filament: list[Path]
    datadir: Path | None = None
    overrides: dict[str, Any] = field(default_factory=dict)
    filament_overrides: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] | None = None
    toolhead: int = 0
    bed_mm: tuple[float, float] | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "machine": str(self.machine),
            "process": str(self.process),
            "filament": [str(item) for item in self.filament],
            "datadir": str(self.datadir) if self.datadir else None,
            "overrides": dict(self.overrides),
            "filament_overrides": dict(self.filament_overrides),
            "options": dict(self.options) if self.options else None,
            "toolhead": int(self.toolhead),
            "bed_mm": list(self.bed_mm) if self.bed_mm else None,
            "warnings": list(self.warnings),
        }


def _expand_filaments(filaments: list[Path], toolhead: int, folder: Path) -> list[Path]:
    """Return one filament file per nozzle up to ``toolhead``.

    OrcaSlicer prints a single-object plate with the first filament unless the
    object is mapped to another one.  Loading ``toolhead + 1`` copies and
    passing ``--load-filament-ids "<toolhead + 1>"`` selects that nozzle while
    keeping every slot on the same material.
    """
    if toolhead <= 0 or not filaments:
        return filaments
    base = filaments[0]
    folder.mkdir(parents=True, exist_ok=True)
    expanded = list(filaments)
    for index in range(1, toolhead + 1):
        target = folder / f"{base.stem}_slot{index + 1}{base.suffix}"
        shutil.copyfile(base, target)
        expanded.append(target)
    return expanded


def _prepare_standalone(
    *,
    machine: Path,
    process: Path,
    filaments: list[Path],
    datadir: Path | None,
    overrides: dict[str, Any],
    filament_overrides: dict[str, str],
    options: dict[str, Any] | None,
    toolhead: int,
    workdir: Path,
    warnings: list[str],
) -> PreparedProfiles:
    """Patch flattened presets that are not inside a vendor bundle.

    Snapmaker U1 profiles are exported as standalone JSON files, so there is
    no ``system/<Vendor>`` tree to copy.  OrcaSlicer accepts these files
    directly, so we only need private copies of the two we modify.
    """
    folder = workdir / "profiles"
    folder.mkdir(parents=True, exist_ok=True)

    def _copy_and_patch(source: Path, values: dict[str, Any]) -> Path:
        target = folder / source.name
        shutil.copyfile(source, target)
        if values:
            data = json.loads(target.read_text(encoding="utf-8-sig"))
            data.update(values)
            target.write_text(
                json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
        return target

    process_copy = _copy_and_patch(process, overrides)
    filament_copy = [_copy_and_patch(item, filament_overrides) for item in filaments]
    filament_copy = _expand_filaments(filament_copy, toolhead, folder)
    warnings.append(
        "process/material overrides were written to standalone copies under the slice "
        "workdir; the installed presets stay untouched"
    )
    return PreparedProfiles(
        machine=machine,
        process=process_copy,
        filament=filament_copy,
        datadir=datadir,
        overrides=overrides,
        filament_overrides=filament_overrides,
        options=options,
        toolhead=toolhead,
        warnings=warnings,
    )


#: Preset JSON is what matters here.  Cover images and bed meshes are GUI assets:
#: skipping them keeps the private copy small without changing preset resolution.
_PROFILE_ASSET_SUFFIXES = (".stl", ".png", ".svg", ".3mf", ".gif", ".jpg", ".webp")


def _copy_profile_tree(source: Path, destination: Path) -> None:
    """Copy a ``system`` profile tree, skipping the GUI assets.

    OrcaSlicer resolves ``inherits`` **across** vendor trees: a Snapmaker
    filament can inherit from the shared ``OrcaFilamentLibrary``, and one preset
    that cannot be resolved makes the whole bundle fail to load.  A private
    datadir therefore has to carry every vendor, not only the one being sliced.

    Symlinks are copied by content rather than recreated: creating a link on
    Windows needs Developer Mode, and a preset tree is small enough that the
    difference does not matter.  Dangling links are skipped rather than fatal.
    """

    def _ignore(directory: str, names: list[str]) -> set[str]:
        return {name for name in names if Path(name).suffix.lower() in _PROFILE_ASSET_SUFFIXES}

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination, ignore=_ignore, ignore_dangling_symlinks=True)


def prepare_profiles(
    target: TargetSettings,
    workdir: Path,
    options: SliceOptions | None = None,
) -> PreparedProfiles:
    """Resolve profiles, applying ``overrides`` through a private datadir copy.

    OrcaSlicer resolves preset files inside its datadir bundle, so editing a
    preset requires a copy of the vendor tree.  While we are at it this keeps
    the user's installed profiles untouched.  PrusaSlicer uses ``.ini`` files
    and ``--load``, so JSON overrides do not apply there.
    """
    machine, process, filaments = resolve_profiles(target)
    adapter = normalise_slicer(target.slicer)
    datadir = Path(target.datadir).expanduser() if target.datadir else None
    bed = parse_machine_bed(machine)
    overrides = {key: _coerce_override(value) for key, value in (target.overrides or {}).items()}
    filament_overrides: dict[str, str] = {}
    options_summary: dict[str, Any] | None = None
    warnings: list[str] = []
    toolhead = int(options.toolhead) if options is not None else 0

    if adapter == "prusaslicer":
        if overrides or filament_overrides or options is not None or toolhead > 0:
            warnings.append(
                "PrusaSlicer applies .ini profiles only: process/material overrides and "
                "toolhead pinning were not applied. Put the values in a copied .ini profile."
            )
        return PreparedProfiles(
            machine=machine,
            process=process,
            filament=filaments,
            datadir=datadir,
            options=options.resolved() if options is not None else None,
            toolhead=toolhead,
            bed_mm=bed,
            warnings=warnings,
        )

    if options is not None:
        options_summary = options.resolved()
        overrides.update(options.process_overrides())
        filament_overrides = options.filament_overrides()

    if not overrides and not filament_overrides and toolhead <= 0:
        return PreparedProfiles(
            machine=machine,
            process=process,
            filament=filaments,
            datadir=datadir,
            options=options_summary,
            toolhead=toolhead,
            bed_mm=bed,
            warnings=warnings,
        )

    try:
        vendor_dir, _bundle = _vendor_root(machine)
    except ConfigError:
        prepared = _prepare_standalone(
            machine=machine,
            process=process,
            filaments=filaments,
            datadir=datadir,
            overrides=overrides,
            filament_overrides=filament_overrides,
            options=options_summary,
            toolhead=toolhead,
            workdir=workdir,
            warnings=warnings,
        )
        prepared.bed_mm = bed
        return prepared
    source_root = datadir or vendor_dir.parent.parent
    copy_root = workdir / "datadir"
    system_copy = copy_root / "system"
    if not system_copy.exists():
        _copy_profile_tree(vendor_dir.parent, system_copy)

    vendor_copy = system_copy / vendor_dir.name
    machine_copy = vendor_copy / "machine" / machine.name
    process_copy = vendor_copy / "process" / process.name
    filament_copy = [vendor_copy / "filament" / item.name for item in filaments]

    if overrides:
        data = json.loads(process_copy.read_text(encoding="utf-8-sig"))
        data.update(overrides)
        process_copy.write_text(
            json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    if filament_overrides:
        for item in filament_copy:
            data = json.loads(item.read_text(encoding="utf-8-sig"))
            data.update(filament_overrides)
            item.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    filament_copy = _expand_filaments(filament_copy, toolhead, vendor_copy / "filament")
    warnings.append(
        "process/material overrides were written to a private copy of the vendor profiles; "
        f"the installed profiles stay untouched ({source_root})"
    )
    return PreparedProfiles(
        machine=machine_copy,
        process=process_copy,
        filament=filament_copy,
        datadir=copy_root,
        overrides=overrides,
        filament_overrides=filament_overrides,
        options=options_summary,
        toolhead=toolhead,
        bed_mm=bed,
        warnings=warnings,
    )


def _merge_preset(base: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    """Merge a child preset over its parent, recursively for nested tables."""
    merged = dict(base)
    for key, value in child.items():
        if key == "inherits":
            continue
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_preset(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_preset(
    path: Path,
    *,
    _seen: set[Path] | None = None,
    _depth: int = 0,
) -> dict[str, Any]:
    """Read a preset and resolve its ``inherits`` chain.

    OrcaSlicer/BambuStudio keep shared values (bed size, machine limits) in a
    parent preset in the same directory.  Reading only the leaf file loses
    them, which is how a Bambu Lab A1 ended up reporting a 200 mm bed instead
    of its 256 mm one.  Missing parents are tolerated: the leaf still loads.
    """
    if _depth > 32:
        return {}
    seen = set() if _seen is None else _seen
    resolved = path.resolve()
    if resolved in seen:
        return {}
    seen.add(resolved)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    parent_name = data.get("inherits")
    if isinstance(parent_name, str) and parent_name:
        parent = path.parent / f"{parent_name}.json"
        if parent.is_file():
            base = load_preset(parent, _seen=seen, _depth=_depth + 1)
            if base:
                data = _merge_preset(base, data)
    data.pop("inherits", None)
    return data


def _parse_ini_bed(text: str) -> tuple[float, float] | None:
    """Read PrusaSlicer's ``bed_shape = 0x0,250x0,...`` line."""
    match = re.search(r"^\s*bed_shape\s*=\s*(.+)$", text, re.MULTILINE)
    if not match:
        return None
    points: list[tuple[float, float]] = []
    for item in match.group(1).split(","):
        try:
            x_text, y_text = item.strip().split("x", 1)
            points.append((float(x_text), float(y_text)))
        except (ValueError, TypeError):
            return None
    if len(points) < 3:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return max(xs) - min(xs), max(ys) - min(ys)


def parse_machine_bed(machine: Path) -> tuple[float, float] | None:
    """Extract the printable bed size from a machine preset (axis-aligned).

    JSON presets are resolved through their ``inherits`` chain; PrusaSlicer
    ``.ini`` files are read from ``bed_shape``.  The result is the axis-aligned
    bounding box of the bed polygon, which is what the fit check needs.
    """
    if machine.suffix.lower() == ".ini":
        try:
            return _parse_ini_bed(machine.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            return None
    data = load_preset(machine)
    raw = data.get("printable_area")
    if not isinstance(raw, list) or len(raw) < 3:
        return None
    points: list[tuple[float, float]] = []
    for item in raw:
        try:
            x_text, y_text = str(item).split("x", 1)
            points.append((float(x_text), float(y_text)))
        except (ValueError, TypeError):
            return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return max(xs) - min(xs), max(ys) - min(ys)


@dataclass(slots=True)
class SliceResult:
    ok: bool
    exit_code: int | None = None
    duration_s: float = 0.0
    stdout: str = ""
    stderr: str = ""
    gcode: Path | None = None
    statistics: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    checks: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    timed_out: bool = False
    hint: str | None = None
    command: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    prepared: PreparedProfiles | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "duration_s": round(self.duration_s, 2),
            "timed_out": self.timed_out,
            "gcode": str(self.gcode) if self.gcode else None,
            "statistics": dict(self.statistics),
            "metadata": dict(self.metadata),
            "checks": dict(self.checks),
            "error": self.error,
            "hint": self.hint,
            "command": list(self.command),
            "warnings": list(self.warnings),
            "stdout_tail": self.stdout[-MAX_OUTPUT_CHARS:],
            "stderr_tail": self.stderr[-MAX_OUTPUT_CHARS:],
        }


def build_command(
    binary: Path,
    prepared: PreparedProfiles,
    *,
    stl: Path,
    outdir: Path,
    supports_statistics: bool,
    adapter: str = "orca",
) -> list[str]:
    adapter = normalise_slicer(adapter)
    if adapter == "prusaslicer":
        command = [str(binary)]
        for profile in (prepared.machine, prepared.process, *prepared.filament):
            command += ["--load", str(profile)]
        output = outdir / f"{stl.stem}.gcode"
        command += ["--export-gcode", "--output", str(output), str(stl)]
        return command
    command = [str(binary)]
    if prepared.datadir is not None:
        command += ["--datadir", str(prepared.datadir)]
    command += [
        "--load-settings",
        f"{prepared.machine};{prepared.process}",
        "--load-filaments",
        ";".join(str(item) for item in prepared.filament),
    ]
    if prepared.toolhead > 0:
        command += ["--load-filament-ids", str(prepared.toolhead + 1)]
    if supports_statistics:
        command.append("--export-statistics")
    command += ["--slice", "0", "--outputdir", str(outdir), str(stl)]
    return command


def _run_slicer(
    command: list[str], *, outdir: Path, budget: float
) -> tuple[int | None, str, str, bool]:
    """Run the slicer CLI once: ``(exit_code, stdout, stderr, timed_out)``."""

    bounded = processes.run_bounded(command, cwd=str(outdir), env=clean_env(), timeout=budget)
    if bounded.start_error is not None:
        raise AdapterUnavailable(f"Could not start the slicer: {bounded.start_error}")
    return bounded.exit_code, bounded.stdout, bounded.stderr, bounded.timed_out


def _gcode_outputs(outdir: Path) -> list[Path]:
    return sorted(outdir.glob("*.gcode"), key=lambda item: item.stat().st_mtime)


def slice_stl(
    stl: Path,
    target: TargetSettings,
    workdir: Path,
    *,
    timeout_s: float | None = None,
    slicer_path: str | None = None,
    options: SliceOptions | None = None,
    flow_calibration: dict[str, Any] | None = None,
    slots: list[dict[str, Any]] | None = None,
    toolhead_count: int | None = None,
    adapter: str | None = None,
) -> SliceResult:
    """Slice ``stl`` with ``target`` and return G-code plus real statistics."""
    stl = Path(stl)
    if not stl.is_file():
        raise NotFound(f"Model not found: {stl}", hint="Build the revision first (model_build).")

    adapter_name = normalise_slicer(adapter or target.slicer)
    binary = find_slicer(slicer_path or target.slicer_path, adapter=adapter_name)
    if binary is None:
        raise AdapterUnavailable("No slicer found", hint=install_hint(adapter_name))
    info = probe_slicer(binary, adapter=adapter_name)
    if not info.found:
        raise AdapterUnavailable(
            f"Slicer did not start: {binary}",
            hint="; ".join(info.problems) or "Run it once from the GUI to finish setup.",
        )
    if info.problems:
        raise AdapterUnavailable(
            f"Slicer {binary.name} is not usable",
            hint="; ".join(info.problems),
        )

    workdir.mkdir(parents=True, exist_ok=True)
    prepared = prepare_profiles(target, workdir, options)
    outdir = workdir / "output"
    outdir.mkdir(parents=True, exist_ok=True)
    budget = float(timeout_s or target.timeout_s or DEFAULT_TIMEOUT_S)
    # A slicer can support a flag without being able to say so: OrcaSlicer on
    # Windows exits 0 with no --help output.  When the flags are unverified, ask
    # for the statistics file anyway and drop the flag if the run yields G-code.
    attempt_statistics = adapter_name != "prusaslicer" and (
        info.supports_statistics or not info.help_text_verified
    )
    command = build_command(
        binary,
        prepared,
        stl=stl,
        outdir=outdir,
        supports_statistics=attempt_statistics,
        adapter=adapter_name,
    )

    started = time.monotonic()
    exit_code, stdout, stderr, timed_out = _run_slicer(command, outdir=outdir, budget=budget)
    retry_note: str | None = None
    if attempt_statistics and not timed_out and not _gcode_outputs(outdir):
        retry_note = (
            "the slicer did not accept --export-statistics (no G-code); "
            "it was sliced again without the flag"
        )
        command = build_command(
            binary,
            prepared,
            stl=stl,
            outdir=outdir,
            supports_statistics=False,
            adapter=adapter_name,
        )
        exit_code, stdout, stderr, timed_out = _run_slicer(
            command, outdir=outdir, budget=budget
        )
    elapsed = time.monotonic() - started

    gcodes = _gcode_outputs(outdir)
    statistics: dict[str, Any] = {}
    stats_files = sorted(
        (item for item in outdir.iterdir() if STATISTICS_RE.match(item.name)),
        key=lambda item: item.stat().st_mtime,
    )
    if stats_files:
        try:
            statistics = json.loads(stats_files[-1].read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            statistics = {}

    warnings = list(prepared.warnings)
    if retry_note:
        warnings.append(retry_note)
    result = SliceResult(
        ok=False,
        exit_code=exit_code,
        duration_s=elapsed,
        stdout=stdout,
        stderr=stderr,
        command=command,
        timed_out=timed_out,
        warnings=warnings,
        prepared=prepared,
    )

    if timed_out:
        result.error = f"slicer exceeded the {budget:.0f}s budget"
        result.hint = "Raise targets.<name>.timeout_s or simplify the model."
        return result
    if not gcodes:
        # The probe could not read --help on this platform, so its note about
        # unverified flags belongs with the failure, not on every good slice.
        result.warnings.extend(info.warnings)
        result.error = f"slicer exited with code {exit_code} and produced no G-code"
        result.hint = (stderr or stdout)[-1200:].strip() or "Run slice_plan to check the profiles."
        return result

    gcode = gcodes[-1]
    metadata = parse_gcode(gcode)
    trim = trim_unused_tool_macros(
        gcode,
        used_tools=metadata.get("toolheads"),
        flow_calibration=flow_calibration,
        slots=slots,
        toolhead_count=toolhead_count,
    )
    metadata["tool_macro_trim"] = trim
    if trim.get("removed_lines"):
        metadata["bytes"] = gcode.stat().st_size
    summary = statistics.get("summary") if isinstance(statistics.get("summary"), dict) else {}
    if metadata.get("total_layers") is None and summary.get("layer_count"):
        metadata["total_layers"] = int(summary["layer_count"])
    if metadata.get("estimated_seconds") is None and summary.get("time"):
        metadata["estimated_seconds"] = int(round(float(summary["time"])))
    if metadata.get("filament_g") is None and summary.get("weight"):
        metadata["filament_g"] = float(summary["weight"])
    if metadata.get("filament_mm") is None:
        filaments = summary.get("filaments") or []
        if filaments and isinstance(filaments[0], dict) and filaments[0].get("length"):
            metadata["filament_mm"] = float(filaments[0]["length"])
    if metadata.get("filament_cm3") is None and summary.get("volume"):
        metadata["filament_cm3"] = round(float(summary["volume"]) / 1000.0, 3)
    result.warnings.extend(metadata.get("warnings", []))
    model_stats = mesh_stats(load_stl(stl))
    bed = prepared.bed_mm or parse_machine_bed(prepared.machine)
    if bed is None and metadata.get("bed_mm"):
        bed = tuple(metadata["bed_mm"])
    result.checks = {
        "gcode_bytes": metadata["bytes"],
        "layers": metadata["total_layers"],
        "estimated_seconds": metadata["estimated_seconds"],
        "filament_g": metadata["filament_g"],
        "printer_model": metadata["printer_model"],
        "gcode_flavor": metadata["gcode_flavor"],
        "model_bbox_mm": model_stats.get("bbox_mm"),
        "model_volume_mm3": model_stats.get("volume_mm3"),
        "model_watertight": model_stats.get("watertight"),
        "bed_mm": list(bed) if bed else None,
        "tool_macro_trim": metadata.get("tool_macro_trim"),
    }
    if bed and model_stats.get("bbox_mm"):
        width, depth = bed
        bbox = model_stats["bbox_mm"]
        if bbox[0] > width or bbox[1] > depth:
            result.warnings.append(
                f"model footprint {bbox[0]:.1f}x{bbox[1]:.1f} mm exceeds the "
                f"{width:.0f}x{depth:.0f} mm bed"
            )
    if (
        metadata.get("printer_model")
        and target.printer_model
        and metadata["printer_model"].strip() != target.printer_model.strip()
    ):
        result.warnings.append(
            f"G-code says printer_model={metadata['printer_model']!r}, "
            f"target says {target.printer_model!r}"
        )

    result.ok = exit_code == 0
    result.gcode = gcode
    result.metadata = metadata
    result.statistics = statistics
    if not result.ok:
        result.error = f"slicer exited with code {exit_code}"
        result.hint = (stderr or stdout)[-1200:].strip() or None
    return result


class SliceStore:
    """Store slice records and their G-code under ``<workspace>/slices``."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def directory(self, slice_id: str) -> Path:
        return self.workspace.slices_dir / validate_slice_id(slice_id)

    def record_path(self, slice_id: str) -> Path:
        return self.directory(slice_id) / "slice.json"

    def save(self, record: dict[str, Any]) -> dict[str, Any]:
        slice_id = validate_slice_id(str(record["slice_id"]))
        path = self.record_path(slice_id)
        atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        return record

    def load(self, slice_id: str) -> dict[str, Any]:
        path = self.record_path(slice_id)
        if not path.is_file():
            raise NotFound(
                f"Slice not found: {slice_id}",
                hint="Slices are produced by slice_run; use job_status for a running job.",
            )
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def save_result(
        self,
        *,
        slice_id: str,
        asset_id: str,
        revision: str,
        target_name: str,
        target: TargetSettings,
        result: SliceResult,
        slicer: SlicerInfo,
        prepared: PreparedProfiles | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved = prepared or result.prepared
        if resolved is None:
            machine, process, filaments = resolve_profiles(target)
            resolved = PreparedProfiles(machine=machine, process=process, filament=filaments)
        record = {
            "slice_id": slice_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "asset_id": asset_id,
            "revision": revision,
            "target": target_name,
            "printer_model": target.printer_model,
            "slicer": slicer.to_dict(),
            "profiles": resolved.to_dict(),
            "options": options if options is not None else resolved.options,
            "command": result.command,
            "ok": result.ok,
            "exit_code": result.exit_code,
            "duration_s": round(result.duration_s, 2),
            "timed_out": result.timed_out,
            "error": result.error,
            "gcode": None,
            "metadata": result.metadata,
            "statistics": result.statistics,
            "checks": result.checks,
            "warnings": result.warnings,
        }
        if result.gcode:
            directory = self.directory(slice_id)
            directory.mkdir(parents=True, exist_ok=True)
            stored = directory / result.gcode.name
            if result.gcode.resolve() != stored.resolve():
                shutil.copyfile(result.gcode, stored)
            data = stored.read_bytes()
            record["gcode"] = {
                "file": stored.name,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            statistics_file = result.gcode.with_name(result.gcode.stem + ".statistics.json")
            if statistics_file.is_file():
                stored_statistics = directory / statistics_file.name
                if statistics_file.resolve() != stored_statistics.resolve():
                    shutil.copyfile(statistics_file, stored_statistics)
                record["statistics_file"] = stored_statistics.name
        return self.save(record)
