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
from .slicer_options import SliceOptions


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


def requests_process_material(options: SliceOptions | None) -> bool:
    """True when options ask for anything besides a toolhead pin."""

    if options is None:
        return False
    return any(
        getattr(options, item.name) is not None
        and getattr(options, item.name) != ""
        and getattr(options, item.name) is not False
        for item in fields(options)
        if item.name != "toolhead"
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
        if overrides or filament_overrides or requests_process_material(options):
            warnings.append(
                "PrusaSlicer applies .ini profiles only: process/material option "
                "overrides were not written to the JSON preset. Put the values in a "
                "copied .ini profile."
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
