"""External slicer process execution and G-code result collection."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import processes
from .cad import clean_env
from .config import TargetSettings
from .errors import AdapterUnavailable, NotFound
from .gcode import parse_gcode, trim_unused_tool_macros
from .mesh import mesh_stats
from .preview import load_stl
from .slicer_discovery import (
    SLICER_ADAPTERS,
    SlicerInfo,
    find_slicer,
    install_hint,
    normalise_slicer,
    probe_slicer,
)
from .slicer_options import SliceOptions
from .slicer_profiles import PreparedProfiles, parse_machine_bed, prepare_profiles

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .registry import Registry


DEFAULT_TIMEOUT_S = 900.0

MAX_OUTPUT_CHARS = 6000

STATISTICS_RE = re.compile(r".*\.statistics\.json$")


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
        exit_code, stdout, stderr, timed_out = _run_slicer(command, outdir=outdir, budget=budget)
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
        result.hint = (stderr or stdout)[
            -1200:
        ].strip() or "Run slice(action='plan') to check the profiles."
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
