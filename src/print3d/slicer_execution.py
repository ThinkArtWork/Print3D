"""External slicer process execution and G-code result collection."""

from __future__ import annotations

import functools
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import processes
from .cache import DEFAULT_MAX_BYTES, Cache, content_key, file_sha256
from .cad import clean_env
from .config import TargetSettings
from .errors import AdapterUnavailable, InvalidArgument, NotFound
from .gcode import parse_gcode, trim_unused_tool_macros
from .mesh import mesh_stats
from .preview import load_stl
from .slicer_discovery import (
    SLICER_ADAPTERS,
    SlicerInfo,
    binary_identity,
    file_digest,
    find_slicer,
    install_hint,
    normalise_slicer,
    open_slicer_cache,
    probe_slicer,
)
from .slicer_options import SliceOptions
from .slicer_profiles import (
    PreparedProfiles,
    parse_machine_bed,
    prepare_profiles,
    preset_chain,
    preset_chain_complete,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .registry import Registry


DEFAULT_TIMEOUT_S = 900.0

MAX_OUTPUT_CHARS = 6000

STATISTICS_RE = re.compile(r".*\.statistics\.json$")

# Parsing the STL is a pure function of the file bytes.  The gate, the plan and
# the slice all want the same mesh statistics; memoizing by path+mtime_ns+size
# means a plan followed by a run parses the model once instead of once per
# stage.  The LRU is bounded so a long-lived server cannot grow it forever.
_MESH_STATS_MEMO_SIZE = 8


@functools.lru_cache(maxsize=_MESH_STATS_MEMO_SIZE)
def _stamped_mesh_stats(resolved: str, mtime_ns: int, size: int) -> dict[str, Any]:
    del mtime_ns, size  # part of the cache key only
    return mesh_stats(load_stl(resolved))


def cached_mesh_stats(stl: str | Path) -> dict[str, Any]:
    """``stats_for_stl`` memoized by (resolved path, mtime_ns, size)."""
    path = Path(stl)
    file_stat = path.stat()
    return dict(_stamped_mesh_stats(str(path.resolve()), file_stat.st_mtime_ns, file_stat.st_size))


@dataclass(frozen=True)
class SlicerAdapter:
    """One slicer backend, built through ``registry.create('slicer', name)``."""

    name: str

    def find(self, explicit: str | None = None) -> Path | None:
        return find_slicer(explicit, adapter=self.name)

    def probe(
        self,
        path: Path | str | None,
        *,
        cache_root: str | Path | None = None,
    ) -> SlicerInfo:
        return probe_slicer(path, adapter=self.name, cache_root=cache_root)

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


#: Workspace cache namespace and schema version for reusable slice results.
SLICE_CACHE_NAMESPACE = "slices"
SLICE_CACHE_SCHEMA = "slice-result-v2"
SLICE_CACHE_MAX_BYTES = DEFAULT_MAX_BYTES

#: Modules that turn (STL, presets, options) into a cached result.  A change to
#: any of them invalidates existing slices; the per-slice schema above is the
#: manual escape hatch for a change this list does not see.
_SLICE_CODE_FILES = (
    "slicer_execution.py",
    "slicer_discovery.py",
    "slicer_options.py",
    "slicer_profiles.py",
    "gcode.py",
    "mesh.py",
    "preview.py",
)


@functools.lru_cache(maxsize=1)
def _slice_code_fingerprint() -> str:
    """Hash the code that turns a slice request into G-code."""
    package_dir = Path(__file__).resolve().parent
    parts = [f"{name}:{file_digest(package_dir / name, '?')}" for name in _SLICE_CODE_FILES]
    return content_key("slice-code", *parts)


def _stable(value: Any) -> str:
    """Deterministic JSON for a cache-key component (dict order must not matter)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _preset_parts(prepared: PreparedProfiles) -> str:
    """Content of every preset file the slicer reads, including parents."""
    roles = [("machine", prepared.machine), ("process", prepared.process)]
    roles += [("filament", item) for item in prepared.filament]
    parts: list[tuple[str, str, str]] = []
    for role, preset in roles:
        for item in preset_chain(Path(preset)):
            digest = file_digest(item, "unreadable") if item.is_file() else "missing"
            parts.append((role, str(item.resolve()), digest))
    return _stable(parts)


def _open_slice_cache(cache_root: str | Path | None) -> Cache | None:
    return open_slicer_cache(cache_root, SLICE_CACHE_NAMESPACE, SLICE_CACHE_SCHEMA)


def _presets_cacheable(prepared: PreparedProfiles) -> bool:
    """Whether every preset the slicer reads can be hashed from local files."""

    return all(
        preset_chain_complete(Path(item))
        for item in (prepared.machine, prepared.process, *prepared.filament)
    )


def _slice_cache_key(
    *,
    stl: Path,
    stl_sha256: str,
    adapter_name: str,
    binary: Path,
    info: SlicerInfo,
    prepared: PreparedProfiles,
    target: TargetSettings,
    flow_calibration: dict[str, Any] | None,
    slots: list[dict[str, Any]] | None,
    toolhead_count: int | None,
) -> str:
    """Every input that can change the G-code this request produces."""
    identity = binary_identity(binary) or (str(binary), 0, 0)
    return content_key(
        SLICE_CACHE_SCHEMA,
        adapter_name,
        stl_sha256 or file_sha256(stl),
        stl.name,
        *identity,
        bool(info.supports_statistics),
        bool(info.help_text_verified),
        target.printer_model or "",
        _preset_parts(prepared),
        int(prepared.toolhead),
        _stable(prepared.overrides),
        _stable(prepared.filament_overrides),
        _stable(prepared.options),
        _stable(flow_calibration),
        _stable(slots),
        toolhead_count,
        _slice_code_fingerprint(),
    )


def _load_cached_slice(
    cache: Cache,
    key: str,
    *,
    binary: Path,
    prepared: PreparedProfiles,
    stl: Path,
    outdir: Path,
    adapter_name: str,
) -> SliceResult | None:
    """Materialize a stored slice into *outdir*, or ``None`` when unusable."""
    data = cache.get_json(key, "result.json")
    if not isinstance(data, dict):
        return None
    gcode_name = data.get("gcode_name")
    if not isinstance(gcode_name, str) or not gcode_name or "/" in gcode_name or "\\" in gcode_name:
        return None
    metadata, statistics = data.get("metadata"), data.get("statistics")
    checks, warnings = data.get("checks"), data.get("warnings")
    if not (
        isinstance(metadata, dict)
        and isinstance(statistics, dict)
        and isinstance(checks, dict)
        and isinstance(warnings, list)
    ):
        return None
    started = time.monotonic()
    gcode = outdir / gcode_name
    if not cache.materialize(key, gcode_name, gcode):
        return None
    if data.get("gcode_bytes") != gcode.stat().st_size:
        return None
    statistics_name = data.get("statistics_name")
    if isinstance(statistics_name, str) and statistics_name:
        cache.materialize(key, statistics_name, outdir / statistics_name)
    attempt_statistics = bool(data.get("attempt_statistics"))
    retried = bool(data.get("retried"))
    command = build_command(
        binary,
        prepared,
        stl=stl,
        outdir=outdir,
        supports_statistics=attempt_statistics and not retried,
        adapter=adapter_name,
    )
    return SliceResult(
        ok=True,
        exit_code=int(data.get("exit_code") or 0),
        duration_s=time.monotonic() - started,
        stdout=str(data.get("stdout") or ""),
        stderr=str(data.get("stderr") or ""),
        gcode=gcode,
        statistics=dict(statistics),
        metadata={
            **metadata,
            "reused": True,
            "cache": "hit",
            "cached_duration_s": float(data.get("duration_s") or 0.0),
        },
        checks=dict(checks),
        command=command,
        warnings=[str(item) for item in warnings],
        prepared=prepared,
    )


def _store_cached_slice(
    cache: Cache | None,
    key: str,
    result: SliceResult,
    *,
    scratch: Path,
    attempt_statistics: bool,
    retried: bool,
) -> None:
    """Publish a successful slice under *key*; failures and timeouts never cache."""
    if cache is None or not key or not result.ok or result.gcode is None:
        return
    gcode = result.gcode
    if not gcode.is_file():
        return
    try:
        stats_name = gcode.stem + ".statistics.json"
        stats_path = gcode.with_name(stats_name)
        files: dict[str, Path] = {gcode.name: gcode}
        entry: dict[str, Any] = {
            "gcode_name": gcode.name,
            "gcode_bytes": gcode.stat().st_size,
            "exit_code": int(result.exit_code or 0),
            "duration_s": round(float(result.duration_s), 3),
            "metadata": dict(result.metadata),
            "statistics": dict(result.statistics),
            "checks": dict(result.checks),
            "warnings": list(result.warnings),
            "stdout": result.stdout[-MAX_OUTPUT_CHARS:],
            "stderr": result.stderr[-MAX_OUTPUT_CHARS:],
            "attempt_statistics": bool(attempt_statistics),
            "retried": bool(retried),
        }
        if stats_path.is_file():
            entry["statistics_name"] = stats_name
            files[stats_name] = stats_path
        scratch_dir = scratch / ".cache-entry"
        scratch_dir.mkdir(parents=True, exist_ok=True)
        meta = scratch_dir / "result.json"
        meta.write_text(json.dumps(entry), encoding="utf-8")
        files["result.json"] = meta
        try:
            cache.put_files(key, files)
            cache.prune(max_bytes=SLICE_CACHE_MAX_BYTES)
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)
    except (OSError, ValueError):
        return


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
    cache_root: str | Path | None = None,
    stl_sha256: str = "",
) -> SliceResult:
    """Slice ``stl`` with ``target`` and return G-code plus real statistics.

    When *cache_root* (a workspace root) is given, a successful slice is stored
    in the workspace ``slices`` cache and an identical request copies the G-code
    back instead of launching the slicer again (10x+ faster).  The key covers
    the STL, every preset the slicer reads (including inherited parents), the
    resolved options/overrides, slicer binary identity, flow-calibration/slot
    inputs and the slice code; a change to any of them misses.  Targets with a
    vendor ``datadir`` are not cached because that tree is not content-hashed.
    """
    stl = Path(stl)
    if not stl.is_file():
        raise NotFound(f"Model not found: {stl}", hint="Build the revision first (model_build).")

    adapter_name = normalise_slicer(adapter or target.slicer)
    binary = find_slicer(slicer_path or target.slicer_path, adapter=adapter_name)
    if binary is None:
        raise AdapterUnavailable("No slicer found", hint=install_hint(adapter_name))
    info = probe_slicer(binary, adapter=adapter_name, cache_root=cache_root)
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
    actual_sha256 = ""
    if stl_sha256:
        actual_sha256 = file_sha256(stl)
        if actual_sha256 != stl_sha256:
            raise InvalidArgument(
                "The model changed after this slice was prepared; refusing to slice stale geometry",
                hint="Call slice(action='run') again so the G-code matches the current revision.",
            )

    prepared = prepare_profiles(target, workdir, options)
    outdir = workdir / "output"
    outdir.mkdir(parents=True, exist_ok=True)

    cache = _open_slice_cache(cache_root)
    cache_key = ""
    cached: SliceResult | None = None
    cacheable = False
    if cache is not None and prepared.datadir is None:
        # A parent outside the leaf directory cannot be hashed reliably, so a
        # conservative miss is better than serving G-code from a partial key.
        try:
            cacheable = _presets_cacheable(prepared)
        except (OSError, ValueError, TypeError):
            cacheable = False
    if cacheable:
        # A cache that cannot be read or keyed must never fail a real slice.
        try:
            cache_key = _slice_cache_key(
                stl=stl,
                stl_sha256=actual_sha256,
                adapter_name=adapter_name,
                binary=binary,
                info=info,
                prepared=prepared,
                target=target,
                flow_calibration=flow_calibration,
                slots=slots,
                toolhead_count=toolhead_count,
            )
            cached = _load_cached_slice(
                cache,
                cache_key,
                binary=binary,
                prepared=prepared,
                stl=stl,
                outdir=outdir,
                adapter_name=adapter_name,
            )
        except (OSError, ValueError, TypeError):
            cache_key = ""
        if cached is not None:
            return cached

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
        command = [item for item in command if item != "--export-statistics"]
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
    model_stats = cached_mesh_stats(stl)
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
    else:
        _store_cached_slice(
            cache,
            cache_key,
            result,
            scratch=workdir,
            attempt_statistics=attempt_statistics,
            retried=retry_note is not None,
        )
    return result
