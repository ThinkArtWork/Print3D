"""Slicer preset resolution, private copies and bed parsing."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .config import TargetSettings
from .errors import ConfigError
from .slicer_discovery import normalise_slicer
from .slicer_options import BED_PLATE_KEYS, MATERIAL_TEMPS, SliceOptions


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


def _vendor_root(machine: Path) -> tuple[Path, Path] | None:
    """Return ``.../system/<Vendor>`` and its ``<Vendor>.json`` bundle."""
    vendor_dir = machine.parent.parent
    bundle = vendor_dir.parent / f"{vendor_dir.name}.json"
    return (vendor_dir, bundle) if bundle.is_file() else None


def _coerce_override(value: Any) -> Any:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return value


def requests_process_material(options: SliceOptions | None) -> bool:
    """True when options ask for anything besides a toolhead pin."""

    if options is None:
        return False
    return any(
        value is not None and value != "" and value is not False
        for item in fields(options)
        if item.name != "toolhead"
        for value in (getattr(options, item.name),)
    )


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


def _patch_json(path: Path, values: dict[str, Any]) -> Path:
    """Merge *values* into an existing JSON preset in place (no-op when empty)."""
    if values:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        data.update(values)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def _included_presets(path: Path) -> list[Path]:
    """Sibling template files named by a Bambu Studio preset's ``include`` list."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    names = data.get("include") if isinstance(data, dict) else None
    if not isinstance(names, list):
        return []
    found: list[Path] = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            continue
        stem = name.strip()
        if Path(stem).name != stem:  # include entries are sibling preset names
            continue
        candidate = path.parent / f"{stem}.json"
        if candidate.is_file():
            found.append(candidate)
    return found


def _materialize_includes(path: Path) -> None:
    """Copy ``include`` template values into a private machine preset.

    Bambu Studio's GUI resolves ``include`` entries (machine_start_gcode and
    friends) from the system preset bundle, but its CLI reads the passed machine
    JSON directly and otherwise falls back to a bare ``G28`` start sequence.
    Without the stock start macro the printer never sees the conditional
    calibration blocks, so Connect's bed-leveling / flow-calibration flags do
    nothing.  Explicit leaf keys win over the templates.
    """
    includes = _included_presets(path)
    if not includes:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    for include in includes:
        try:
            template = json.loads(include.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(template, dict):
            continue
        for key, value in template.items():
            if key in {"name", "instantiation", "include", "inherits"}:
                continue
            data.setdefault(key, value)
    data.pop("include", None)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


#: Bed-temperature keys a slicer start gcode can read, and the bed temperature
#: Bambu Studio targets slice at when nothing overrides it.  Bambu Studio's
#: built-in printer start gcode falls back to 35 °C with no override, which
#: delaminated a PLA cube on the A1's textured PEI plate (2027-01-02); the
#: user's standing default for the default plate is 65 °C.  Every plate key is
#: set so an explicit plate pick without bed_temp also stays in PLA range.
_BED_KEYS = frozenset(
    {"bed_temperature", "first_layer_bed_temperature"}
    | {
        f"{plate}{suffix}"
        for plate in BED_PLATE_KEYS
        for suffix in ("_temp", "_temp_initial_layer")
    }
)
_BED_DEFAULT_OVERRIDES: dict[str, str] = {
    "bed_temperature": "65",
    "first_layer_bed_temperature": "65",
    **{f"{plate}_temp": "65" for plate in BED_PLATE_KEYS},
    **{f"{plate}_temp_initial_layer": "65" for plate in BED_PLATE_KEYS},
}


def _has_bed_override(*sources: dict[str, Any]) -> bool:
    """True when any source already pins one of the bed-temperature keys."""
    return any(key in source for source in sources for key in _BED_KEYS)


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
    filament_overrides: dict[str, Any] = {}
    options_summary = options.resolved() if options is not None else None
    warnings: list[str] = []
    toolhead = int(options.toolhead) if options is not None else 0
    machine_includes = _included_presets(machine)

    if adapter == "prusaslicer":
        if overrides or filament_overrides or requests_process_material(options):
            warnings.append(
                "PrusaSlicer applies .ini profiles only: process/material option "
                "overrides were not written to the JSON preset. Put the values in a "
                "copied .ini profile."
            )
    elif options is not None:
        overrides.update(options.process_overrides())
        filament_overrides = options.filament_overrides()
        material = options.material.strip().upper()
        if (
            adapter != "bambustudio"
            and options.bed_temp is None
            and (not material or material not in MATERIAL_TEMPS)
        ):
            # The 65 °C default only covers Bambu Studio's 35 °C start-gcode
            # fallback; other slicers keep their preset bed temperature.
            filament_overrides = {
                key: value for key, value in filament_overrides.items() if key not in _BED_KEYS
            }

    if adapter == "bambustudio" and not _has_bed_override(overrides, filament_overrides):
        # Without an override Bambu Studio's built-in start gcode heats the bed
        # to 35 °C (2027-01-02 A1 delamination); pin the standing 65 °C default.
        filament_overrides.update(_BED_DEFAULT_OVERRIDES)

    if adapter == "prusaslicer" or (
        not overrides and not filament_overrides and toolhead <= 0 and not machine_includes
    ):
        return PreparedProfiles(
            machine,
            process,
            filaments,
            datadir,
            options=options_summary,
            toolhead=toolhead,
            bed_mm=bed,
            warnings=warnings,
        )

    # vendor presets: patch the files inside a private copy of the preset tree;
    # flattened presets: copy and patch only the files we actually touch.
    vendor = _vendor_root(machine)
    if vendor is None:
        folder = workdir / "profiles"
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(process, folder / process.name)
        for item in filaments:
            shutil.copyfile(item, folder / item.name)
        if machine_includes:
            shutil.copyfile(machine, folder / machine.name)
            for include in machine_includes:
                shutil.copyfile(include, folder / include.name)
            machine_copy = folder / machine.name
        else:
            machine_copy = machine
        datadir_copy = datadir
        process_copy = folder / process.name
        filament_copy = [folder / item.name for item in filaments]
        warning = (
            "process/material overrides were written to standalone copies under the slice "
            "workdir; the installed presets stay untouched"
        )
    else:
        vendor_dir, _bundle = vendor
        source_root = datadir or vendor_dir.parent.parent
        datadir_copy = workdir / "datadir"
        system_copy = datadir_copy / "system"
        if not system_copy.exists():
            _copy_profile_tree(vendor_dir.parent, system_copy)
        vendor_copy = system_copy / vendor_dir.name
        machine_copy = vendor_copy / "machine" / machine.name
        process_copy = vendor_copy / "process" / process.name
        filament_copy = [vendor_copy / "filament" / item.name for item in filaments]
        warning = (
            "process/material overrides were written to a private copy of the vendor profiles; "
            f"the installed profiles stay untouched ({source_root})"
        )
    _materialize_includes(machine_copy)
    _patch_json(process_copy, overrides)
    for item in filament_copy:
        _patch_json(item, filament_overrides)
    filament_copy = _expand_filaments(filament_copy, toolhead, filament_copy[0].parent)
    warnings.append(warning)
    return PreparedProfiles(
        machine_copy,
        process_copy,
        filament_copy,
        datadir_copy,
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


def preset_chain(path: Path) -> list[Path]:
    """The preset and its same-directory ``inherits`` parents, leaf first.

    The slicer reads inherited parents too, so keying only the leaf preset would
    serve stale G-code when e.g. a shared machine preset changes.
    """
    chain: list[Path] = []
    seen: set[Path] = set()
    current = Path(path)
    while len(chain) < 33:
        resolved = current.resolve()
        if resolved in seen:
            break
        seen.add(resolved)
        chain.append(current)
        try:
            data = json.loads(current.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            break
        parent = data.get("inherits") if isinstance(data, dict) else None
        if not isinstance(parent, str) or not parent:
            break
        current = current.parent / f"{parent}.json"
    return chain


def preset_chain_complete(path: Path) -> bool:
    """Whether every JSON ``inherits`` parent is readable in the same directory.

    OrcaSlicer can resolve a preset name across vendor and shared-library trees,
    but the slice cache only hashes files it can see.  When a parent lives
    outside the leaf's directory, the cache cannot prove it has read every input
    and the caller must run the slicer instead.  PrusaSlicer ``.ini`` profiles
    have no JSON inheritance and are safe to hash as a single file.
    """

    current = Path(path)
    if current.suffix.lower() != ".json":
        return True
    seen: set[Path] = set()
    for _ in range(33):
        try:
            resolved = current.resolve()
        except (OSError, RuntimeError):
            return False
        if resolved in seen:
            return False
        seen.add(resolved)
        try:
            data = json.loads(current.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict):
            return False
        parent = data.get("inherits")
        if not isinstance(parent, str) or not parent.strip():
            return True
        current = current.parent / f"{parent}.json"
        if not current.is_file():
            return False
    return False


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
    del _seen, _depth  # kept for compatibility with the old recursive walk
    merged: dict[str, Any] = {}
    for item in reversed(preset_chain(path)):
        try:
            data = json.loads(item.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            merged = _merge_preset(merged, data)
    return merged


def _bed_extent(raw: list[Any]) -> tuple[float, float] | None:
    """Axis-aligned size of a ``"xXy"`` bed polygon; ``None`` when unusable."""
    points: list[tuple[float, float]] = []
    for item in raw:
        try:
            x_text, y_text = str(item).split("x", 1)
            points.append((float(x_text), float(y_text)))
        except (ValueError, TypeError):
            return None
    if len(points) < 3:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return max(xs) - min(xs), max(ys) - min(ys)


def _parse_ini_bed(text: str) -> tuple[float, float] | None:
    """Read PrusaSlicer's ``bed_shape = 0x0,250x0,...`` line."""
    match = re.search(r"^\s*bed_shape\s*=\s*(.+)$", text, re.MULTILINE)
    if not match:
        return None
    return _bed_extent(match.group(1).split(","))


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
    if not isinstance(raw, list):
        return None
    return _bed_extent(raw)
