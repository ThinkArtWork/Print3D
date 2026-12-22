"""Shared helpers used by more than one tool module."""

from __future__ import annotations

import base64
import contextlib
import functools
import inspect
import json
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult, ImageContent, TextContent

from ..assets import AssetStore, GeometryRef, validate_asset_id
from ..config import (
    ImageProviderSettings,
    PrinterSettings,
)
from ..errors import (
    AdapterUnavailable,
    ConfirmationMismatch,
    InvalidArgument,
    NotFound,
    Print3DError,
)
from ..images import validate_external_image
from ..runtime import Runtime, tool_error
from ..slicers import (
    BUILD_PLATES,
    SliceOptions,
    normalise_build_plate,
    parse_machine_bed,
    resolve_profiles,
)
from ..viewer import (
    MAX_VIEW_TRIANGLES,
    entries_within_budget,
    entry_from_stl,
    write_collection_viewer,
    write_legacy_redirect,
)

GCODE_CAPABLE_ADAPTERS = {"moonraker", "octoprint"}

#: The one way a client should poll a background job: the summary view keeps a
#: long poll loop cheap; the caller fetches the full result exactly once, after
#: the job reaches a terminal state.
POLL_SUMMARY_HINT = (
    'Poll job_status(job_id, view="summary") until state is terminal; '
    "then call job_status(job_id) once for the full result."
)


def resolve_revision(
    assets: AssetStore,
    asset_id: str,
    revision: str = "",
    *,
    not_found: bool = False,
    no_revisions_hint: str = "Call model_write first.",
    no_revisions_message: str = "",
    geometry: GeometryRef | None = None,
) -> tuple[dict[str, Any], str, Path]:
    """Load one readable asset revision without changing the caller's error contract.

    Callers that permit legacy or failed-revision analysis keep their existing
    policy and do not use this helper. Here failed revisions stay unreadable even
    when named explicitly, so printable evidence cannot use a failed build.

    ``geometry`` is an optional request-scoped reference that
    :meth:`AssetStore.require_geometry` binds to the verified STL; later steps in
    the same synchronous request (print gate, slice source) then reuse its digest
    instead of hashing the file again.
    """

    manifest = assets.load(asset_id)
    target = revision or assets.latest_revision(manifest) or ""
    if not target:
        error_type = NotFound if not_found else InvalidArgument
        raise error_type(
            no_revisions_message or f"Asset {asset_id} has no revisions",
            hint=no_revisions_hint,
        )
    assets.require_geometry(manifest, target, not_found=not_found, geometry=geometry)
    return manifest, target, assets.revision_dir(asset_id, target)


def load_asset(rt: Runtime, asset_id: str) -> tuple[AssetStore, dict[str, Any]]:
    """Validate an asset id and load its manifest for a tool action."""
    validate_asset_id(asset_id)
    assets = AssetStore(rt.workspace)
    return assets, assets.load(asset_id)


def load_revision(
    rt: Runtime,
    asset_id: str,
    revision: str = "",
    *,
    not_found: bool = False,
    no_revisions_hint: str = "Call model_write first.",
    no_revisions_message: str = "",
    geometry: GeometryRef | None = None,
) -> tuple[AssetStore, dict[str, Any], str, Path]:
    """Validate an asset id, resolve one usable revision and require its geometry."""
    validate_asset_id(asset_id)
    assets = AssetStore(rt.workspace)
    manifest, target, directory = resolve_revision(
        assets,
        asset_id,
        revision,
        not_found=not_found,
        no_revisions_hint=no_revisions_hint,
        no_revisions_message=no_revisions_message,
        geometry=geometry,
    )
    return assets, manifest, target, directory


def written_revision(
    rt: Runtime,
    asset_id: str,
    revision: str = "",
    *,
    latest: str = "written",
    no_revisions_hint: str | None = "Call model_write first.",
) -> tuple[AssetStore, dict[str, Any], str]:
    """Load an asset and resolve the revision a write or listing tool acts on.

    ``latest="written"`` picks the newest revision even when it never built
    (write tools); ``latest="usable"`` picks the newest revision that has
    geometry (read-only tools) without requiring its artifacts.
    """
    assets, manifest = load_asset(rt, asset_id)
    target = revision or (
        assets.latest_written(manifest) if latest == "written" else assets.latest_revision(manifest)
    )
    if not target:
        if no_revisions_hint:
            raise InvalidArgument(f"Asset {asset_id} has no revisions", hint=no_revisions_hint)
        raise InvalidArgument(f"Asset {asset_id} has no revisions")
    return assets, manifest, target


def revision_row(manifest: dict[str, Any], revision: str) -> dict[str, Any]:
    """Return one revision row without raising when it is absent."""
    for item in manifest.get("revisions") or []:
        if item.get("revision") == revision:
            return item
    return {}


def number_value(value: Any, name: str, *, minimum: float = 0.0) -> float:
    """Return a finite number >= ``minimum``, rejecting bools and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidArgument(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < minimum:
        raise InvalidArgument(f"{name} must be >= {minimum:g}")
    return number


def confirm_or_raise(confirm: str, expected: str, *, hint: str | None = None) -> None:
    """Require the caller to echo the exact expected confirmation string."""
    if confirm == expected:
        return
    raise ConfirmationMismatch(
        f"confirm must be exactly {expected!r}",
        hint=hint or f"Call again with confirm={expected!r}.",
        details={"expected": expected, "received": confirm},
    )


ATTACH_MODES = ("iso", "all", "none")


def _select_images(
    images: list[tuple[bytes, str, str | None]], attach: str
) -> list[tuple[bytes, str, str | None]]:
    """Keep only the images the caller asked to inline; paths stay in the payload."""

    mode = (attach or "all").strip().lower()
    if mode not in ATTACH_MODES:
        raise InvalidArgument("attach must be 'iso', 'all' or 'none'")
    if mode == "all":
        return images
    if mode == "none":
        return []
    selected = [item for item in images if "iso" in (item[2] or "").lower()]
    return selected or images[:1]


def _image_result(
    payload: dict[str, Any], images: list[tuple[bytes, str, str | None]]
) -> CallToolResult:
    """Return structured JSON and image blocks in a single tool result."""

    content: list[Any] = [
        TextContent(type="text", text=json.dumps(payload, indent=2, ensure_ascii=False))
    ]
    for data, mime, label in images:
        if label:
            content.append(TextContent(type="text", text=label))
        content.append(
            ImageContent(
                type="image",
                data=base64.b64encode(data).decode("ascii"),
                mimeType=mime,
            )
        )
    return CallToolResult(content=content, structuredContent=payload)


def _image_settings(rt: Runtime, provider: str) -> tuple[str, ImageProviderSettings]:
    configured = rt.loaded.config.images
    if provider:
        settings = configured.get(provider)
        if settings is None:
            known = ", ".join(sorted(configured)) or "(none)"
            raise InvalidArgument(
                f"Unknown image provider: {provider}",
                hint=f"Configured image providers: {known}",
            )
        provider_id = provider
    else:
        enabled = [(name, item) for name, item in sorted(configured.items()) if item.enabled]
        if not enabled:
            raise AdapterUnavailable(
                "No image provider is enabled",
                hint="Enable one under images.<id> in config.json, or add a key.",
            )
        provider_id, settings = enabled[0]
    if not settings.enabled:
        raise AdapterUnavailable(
            f"Image provider {provider_id!r} is disabled in config",
            hint=f"Set config.images.{provider_id}.enabled = true.",
        )
    return provider_id, settings


def _reference_meta(rt: Runtime, path: Path) -> dict[str, Any]:
    """Read the meta.json of a stored reference, when the path is one."""
    meta_path = path.parent / "meta.json"
    try:
        path.relative_to(rt.workspace.references_dir)
    except ValueError:
        return {"source_path": rt.workspace.rel(path)}
    if meta_path.is_file():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict):
            return data
    return {"source_path": rt.workspace.rel(path)}


def _printer_entry(rt: Runtime, printer_id: str) -> PrinterSettings:
    for entry in rt.loaded.config.printers:
        if entry.id == printer_id:
            return entry
    known = ", ".join(entry.id for entry in rt.loaded.config.printers) or "(none)"
    raise NotFound(
        f"Unknown printer: {printer_id}",
        hint=f"Configured printers: {known}. Add one with printer(action='save').",
    )


def _bed_for_target(rt: Runtime, target: str) -> tuple[float, float] | None:
    """Resolve a target's bed size, or None when no target was given."""
    if not target:
        return None
    configured = rt.loaded.config.target(target)
    machine, _process, _filaments = resolve_profiles(configured)
    return parse_machine_bed(machine)


def _printer_capabilities(entry: Any, *, adapter: Any = None) -> dict[str, Any]:
    """What this printer/adapter pair can do beyond the basic upload/start contract."""
    calibration = dict(entry.flow_calibration or {})
    return {
        "build_plates": list(entry.build_plates or BUILD_PLATES),
        "build_plate_default": entry.build_plate or None,
        "build_plate_detection": bool(entry.plate_keys) or bool(getattr(adapter, "plate_keys", [])),
        "slots": len(entry.slots or []),
        "flow_calibration": {
            "supported": bool(calibration.get("enable_gcode"))
            and entry.adapter.lower() in GCODE_CAPABLE_ADAPTERS,
            "factors_configured": bool(calibration.get("factors_url")),
            "trim_unused_tools": bool(calibration.get("trim_unused_tools")),
            "tool_macros": list(calibration.get("tool_macros") or []),
        },
    }


def _apply_slot(
    rt: Runtime,
    options: SliceOptions | None,
    *,
    printer_id: str,
    slot: int,
    build_plate: str = "",
) -> tuple[SliceOptions | None, dict[str, Any] | None]:
    """Resolve a printer's filament slot and build plate for one slice."""
    entry = _printer_entry(rt, printer_id) if printer_id else None
    plate = normalise_build_plate(build_plate)
    if not plate and entry is not None:
        plate = normalise_build_plate(entry.build_plate)
    slot = int(slot) if slot is not None else -1
    if plate and entry is not None and entry.build_plates and plate not in entry.build_plates:
        raise InvalidArgument(
            f"printer {printer_id} does not list build plate {plate!r}",
            details={"supported": list(entry.build_plates)},
            hint="Pick one of the supported plates or update printer(action='save', build_plates=[...]).",
        )
    if slot < 0 and not plate:
        return options, None
    if slot > 15:
        raise InvalidArgument("slot must be between 0 and 15")
    info: dict[str, Any] = {
        "slot": slot if slot >= 0 else None,
        "printer": printer_id or None,
        "build_plate": plate or None,
    }
    material = ""
    if entry is not None and slot >= 0:
        table = list(entry.slots or [])
        if table and slot >= len(table):
            raise InvalidArgument(
                f"printer {printer_id} has {len(table)} configured slot(s), not {slot + 1}",
                hint="Update the slot table with printer(action='save', slots=[...]).",
            )
        meta = table[slot] if slot < len(table) else {}
        material = str(meta.get("material") or "").upper()
        info.update(
            {
                "material": material or None,
                "color": meta.get("color"),
                "name": meta.get("name"),
                "configured": bool(meta),
            }
        )
    requested = (options.material if options is not None else "").strip().upper()
    if material and requested and material != requested:
        raise InvalidArgument(
            f"slot {slot} on {printer_id} holds {material}, but material={requested} was requested",
            details={"slot_material": material, "requested": requested},
            hint="Pick the slot with the requested material, or update printer(action='save', slots=[...]).",
        )
    chosen = material or requested
    if options is None:
        options = SliceOptions()
    if slot >= 0:
        options.toolhead = slot
    if chosen:
        options.material = chosen
    if plate:
        options.build_plate = plate
    if chosen:
        info["material"] = chosen
    return options, info


@dataclass(frozen=True)
class NumericOptionRule:
    """One numeric MCP slice option and how it becomes a SliceOptions field."""

    name: str
    mode: str
    sentinel: float | None = None


# The order is the historical parse order, so the first invalid field still
# raises the same error as before.  ``0`` is unset for positive modes; density,
# pressure advance and fan values keep an explicit zero.
NUMERIC_OPTION_RULES: tuple[NumericOptionRule, ...] = (
    NumericOptionRule("layer_height", "positive_float"),
    NumericOptionRule("infill_density", "nonnegative_float", -1),
    NumericOptionRule("walls", "positive_int"),
    NumericOptionRule("top_shells", "positive_int"),
    NumericOptionRule("bottom_shells", "positive_int"),
    NumericOptionRule("bed_temp", "positive_int"),
    NumericOptionRule("nozzle_temp", "positive_int"),
    NumericOptionRule("flow_ratio", "positive_float"),
    NumericOptionRule("pressure_advance", "nonnegative_float", -1),
    NumericOptionRule("line_width", "positive_float"),
    NumericOptionRule("outer_wall_line_width", "positive_float"),
    NumericOptionRule("inner_wall_line_width", "positive_float"),
    NumericOptionRule("top_surface_line_width", "positive_float"),
    NumericOptionRule("fan_speed", "nonnegative_int", -1),
    NumericOptionRule("aux_fan_speed", "nonnegative_int", -1),
    NumericOptionRule("fan_first_layers", "nonnegative_int", -1),
)


def _slice_option_value(rule: NumericOptionRule, value: object) -> float | int | None:
    """Parse one numeric option while preserving the historical bool/zero rules."""

    if value is None:
        return None
    # bool is an int subclass; the old parser accepted it as 1/0.  Keep that
    # behaviour so this refactor stays output-compatible.
    if isinstance(value, bool):
        value = 1.0 if value else 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InvalidArgument(f"{rule.name} must be a number", details={"value": value}) from None
    if not math.isfinite(number):
        raise InvalidArgument(f"{rule.name} must be finite", details={"value": value})
    if rule.sentinel is not None and number == rule.sentinel:
        return None
    if number < 0:
        raise InvalidArgument(
            f"{rule.name} must be positive or left unset (got {value})",
            hint="Omit the option or pass a positive value; 0 means unset.",
        )
    if number == 0 and rule.mode.startswith("positive"):
        return None
    if rule.mode.endswith("_int"):
        return int(number)
    return float(number)


def _slice_options(
    *,
    material: str = "",
    layer_height: float = 0,
    infill: str = "",
    infill_density: float = -1,
    walls: int = 0,
    top_shells: int = 0,
    bottom_shells: int = 0,
    strength: str = "",
    bed_temp: int = 0,
    nozzle_temp: int = 0,
    build_plate: str = "",
    flow_ratio: float = 0,
    pressure_advance: float = -1,
    line_width: float = 0,
    outer_wall_line_width: float = 0,
    inner_wall_line_width: float = 0,
    top_surface_line_width: float = 0,
    arc_fitting: bool = False,
    fan_speed: int = -1,
    aux_fan_speed: int = -1,
    fan_first_layers: int = -1,
) -> SliceOptions | None:
    """Build SliceOptions from MCP arguments (0 / -1 mean "unset").

    A negative value is an error, not "unset": silently dropping it hides a bad
    argument behind a slice that looks successful.  The ``-1`` defaults on
    ``infill_density``/``pressure_advance``/fan fields are the sentinel.
    """

    incoming: dict[str, object] = {
        "layer_height": layer_height,
        "infill_density": infill_density,
        "walls": walls,
        "top_shells": top_shells,
        "bottom_shells": bottom_shells,
        "bed_temp": bed_temp,
        "nozzle_temp": nozzle_temp,
        "flow_ratio": flow_ratio,
        "pressure_advance": pressure_advance,
        "line_width": line_width,
        "outer_wall_line_width": outer_wall_line_width,
        "inner_wall_line_width": inner_wall_line_width,
        "top_surface_line_width": top_surface_line_width,
        "fan_speed": fan_speed,
        "aux_fan_speed": aux_fan_speed,
        "fan_first_layers": fan_first_layers,
    }
    values = {
        rule.name: _slice_option_value(rule, incoming[rule.name]) for rule in NUMERIC_OPTION_RULES
    }
    options = SliceOptions(
        material=(material or "").strip(),
        build_plate=(build_plate or "").strip(),
        infill=(infill or "").strip(),
        strength=(strength or "").strip(),
        arc_fitting=bool(arc_fitting),
        **values,
    )
    if options.resolved() == SliceOptions().resolved():
        return None
    return options


SLICE_OPTION_KEYS = frozenset(
    {
        "material",
        "layer_height",
        "infill",
        "infill_density",
        "walls",
        "top_shells",
        "bottom_shells",
        "strength",
        "bed_temp",
        "nozzle_temp",
        "build_plate",
        "flow_ratio",
        "pressure_advance",
        "line_width",
        "outer_wall_line_width",
        "inner_wall_line_width",
        "top_surface_line_width",
        "arc_fitting",
        "fan_speed",
        "aux_fan_speed",
        "fan_first_layers",
    }
)


def _slice_options_from(raw: dict[str, Any] | None) -> SliceOptions | None:
    """Build SliceOptions from one JSON object instead of 21 keyword arguments."""
    if not raw:
        return None
    unknown = sorted(set(raw) - SLICE_OPTION_KEYS)
    if unknown:
        raise InvalidArgument(
            f"unknown slice options: {', '.join(unknown)}",
            hint=f"Allowed: {', '.join(sorted(SLICE_OPTION_KEYS))}.",
        )
    return _slice_options(**{key: raw[key] for key in raw})


LOGGER = logging.getLogger(__name__)

ToolResult = dict[str, Any]


def tool_payload(*, ok: bool = True, writes: bool = False, **fields: Any) -> ToolResult:
    """Return one structured tool result with the standard envelope head.

    The two standard keys stay first so a serialised payload keeps its
    historical shape; callers supply the remaining fields by keyword.
    """
    return {"ok": ok, "writes_performed": writes, **fields}


def _failure(exc: BaseException) -> ToolResult:
    if isinstance(exc, Print3DError):
        return tool_error(exc)
    LOGGER.exception("Unhandled tool failure", exc_info=exc)
    return tool_error(Print3DError("Tool execution failed", code="internal_error"))


def tool_errors(
    fn: Callable[..., ToolResult] | Callable[..., Awaitable[ToolResult]],
) -> Callable[..., ToolResult | Awaitable[ToolResult]]:
    """Convert expected failures and unexpected exceptions to one MCP envelope."""

    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> ToolResult:
            try:
                return await fn(*args, **kwargs)
            except Exception as exc:  # boundary: never leak a protocol-level error
                return _failure(exc)

        return async_wrapper

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> ToolResult:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # boundary: never leak a protocol-level error
            return _failure(exc)

    return wrapper


def _valid_printability_report(value: Any) -> bool:
    """Whether a cached printability report has every field callers read."""

    return (
        isinstance(value, dict)
        and isinstance(value.get("issues"), list)
        and isinstance(value.get("metrics"), dict)
        and isinstance(value.get("wall"), dict)
        and {
            "score",
            "watertight",
            "boundary_edges",
            "nonmanifold_edges",
            "degenerate_triangles",
            "bed_mm",
            "suggestions",
        }
        <= value.keys()
    )


def _printability_report(
    stl: str | Path,
    *,
    workspace: Any | None = None,
    geometry: GeometryRef | None = None,
    bed: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Return the full printability report, cached once for the gate and the tool.

    The report is a pure function of the STL bytes, the bed size and the code
    that reads the mesh (printability, preview, mesh and this module).  When
    ``workspace`` is given the whole report is cached under the ``printability``
    namespace, so ``_print_gate`` (build, slice, send) and ``printability_check``
    share one parse instead of paying for one each.

    ``geometry`` is the optional request-scoped digest reference from
    :func:`load_revision`; when it carries the verified STL digest the cache key
    uses that instead of hashing the file again in the same request.
    """

    from ..printability import mesh_from_stl, printability_report

    path = Path(stl)
    if geometry is not None and geometry.path is not None and geometry.path != path:
        raise ValueError(f"geometry reference points at {geometry.path}, not {path}")
    cache = None
    key = ""
    if workspace is not None:
        try:
            from .. import mesh as mesh_module
            from .. import preview as preview_module
            from .. import printability as printability_module
            from ..cache import content_key, file_sha256, open_cache

            stl_digest = geometry.sha256() if geometry is not None else file_sha256(path)
            key = content_key(
                stl_digest,
                json.dumps(bed, sort_keys=True, default=str),
                file_sha256(Path(__file__)),
                file_sha256(Path(printability_module.__file__)),
                file_sha256(Path(preview_module.__file__)),
                file_sha256(Path(mesh_module.__file__)),
            )
            cache = open_cache(workspace.root, "printability")
            cached = cache.get_json(key)
            if _valid_printability_report(cached):
                return cached
        except (OSError, ValueError):
            cache = None
    triangles, normals, areas = mesh_from_stl(path)
    report = printability_report(triangles, normals, areas, bed=bed)
    if cache is not None:
        with contextlib.suppress(OSError, ValueError):
            cache.put_json(key, report)
            cache.maybe_prune()
    return report


def _print_gate(
    stl: str | Path, *, workspace: Any | None = None, geometry: GeometryRef | None = None
) -> dict[str, Any]:
    """Cheap blocking gate for the print pipeline: empty or open meshes.

    The verdict is derived from the cached full printability report, so the gate
    and ``printability_check`` share one mesh parse per STL instead of one each.
    The gate is always evaluated against the default (bed-less) report: a target
    bed can add a ``bed_overflow`` error that is not a gate failure.
    """

    report = _printability_report(stl, workspace=workspace, geometry=geometry)
    blocking = [
        issue
        for issue in report["issues"]
        if issue["severity"] == "error" and issue["code"] in {"empty", "not_watertight"}
    ]
    gate = {
        "status": "fail" if blocking else ("warn" if report["issues"] else "pass"),
        "watertight": report["watertight"],
        "boundary_edges": report["boundary_edges"],
        "nonmanifold_edges": report["nonmanifold_edges"],
        "degenerate_triangles": report["degenerate_triangles"],
        "issues": blocking[:5],
    }
    return gate


def _require_printable(
    stl: str | Path,
    *,
    allow_open: bool,
    action: str,
    workspace: Any | None = None,
    geometry: GeometryRef | None = None,
) -> dict[str, Any]:
    """Return the print gate, refusing an open or empty mesh unless the caller opts in."""
    gate = _print_gate(stl, workspace=workspace, geometry=geometry)
    if allow_open or gate["status"] != "fail":
        return gate
    from ..errors import ErrorCode, Print3DError

    first = gate["issues"][0]["message"] if gate["issues"] else "the mesh is not printable"
    raise Print3DError(
        f"{action} refused: {first}",
        code=ErrorCode.NOT_PRINTABLE,
        hint=(
            "Fix the mesh and rebuild, or pass allow_open=True if the open surface is "
            "intentional. Run printability_check for the full report."
        ),
        details={"print_gate": gate},
    )


_VIEWER_CACHE_FIELDS = (
    "viewer_path",
    "viewer_file",
    "viewer_revision",
    "viewer_revisions",
    "viewer_triangles",
    "viewer_bytes",
)


def _restore_viewer(rt: Runtime, asset_dir: Path, cached: Any) -> dict[str, Any] | None:
    """Reuse a cached viewer only when its document is still the cached one.

    Every selection writes the same ``viewer.html``; the digest check keeps a
    hit from handing out another revision's document after the user switched
    views.
    """

    if not isinstance(cached, dict):
        return None
    viewer = cached.get("viewer")
    digest = cached.get("sha256")
    if (
        not isinstance(viewer, dict)
        or not isinstance(digest, str)
        or not digest
        or any(field not in viewer for field in _VIEWER_CACHE_FIELDS)
    ):
        return None
    viewer_path = viewer.get("viewer_path")
    if not isinstance(viewer_path, str) or not viewer_path:
        return None
    candidate = Path(viewer_path)
    viewer_file = candidate if candidate.is_absolute() else rt.workspace.root / candidate
    try:
        from ..cache import file_sha256

        if (
            not viewer_file.is_file()
            or not (asset_dir / "viewer.html").is_file()
            or viewer_file.stat().st_size != viewer.get("viewer_bytes")
            or file_sha256(viewer_file) != digest
        ):
            return None
    except (OSError, ValueError):
        return None
    restored = {field: viewer[field] for field in _VIEWER_CACHE_FIELDS}
    restored["viewer_file"] = str(viewer_file)
    if "viewer_skipped_revisions" in viewer:
        restored["viewer_skipped_revisions"] = viewer["viewer_skipped_revisions"]
    return restored


def _asset_viewer(
    rt: Runtime, assets: AssetStore, manifest: dict[str, Any], *, selected: str = ""
) -> dict[str, Any]:
    """Best-effort version-switchable viewer for the revisions that fit its budget.

    The HTML is a pure function of the manifest's viewer fields, each STL's
    content digest, the name/selection and the viewer code.  Rebuilding the same
    revision changes only build metadata, so the cached result is reused instead
    of re-encoding every STL and rewriting the whole document.  Any changed
    input, missing file or unusable cache entry falls back to a normal build.
    """

    asset_id = manifest["asset_id"]
    name = str(manifest.get("name") or "")
    revision_signature: list[tuple[str, str, Any, str]] = []
    for item in manifest.get("revisions", []):
        revision = str(item.get("revision") or "")
        if not revision:
            continue
        stl = assets.revision_dir(asset_id, revision) / "model.stl"
        if not stl.is_file():
            continue
        checks = (item.get("build") or {}).get("checks") or {}
        digest = str((item.get("artifacts") or {}).get("model.stl") or "")
        if not digest:
            try:
                from ..cache import file_sha256

                digest = file_sha256(stl)
            except OSError:
                continue
        revision_signature.append(
            (revision, str(item.get("created_at") or ""), checks.get("volume_mm3"), digest)
        )
    if not revision_signature:
        return {}
    cache = None
    cache_key = ""
    cached_viewer: Any = None
    try:
        from .. import mesh as mesh_module
        from .. import preview as preview_module
        from .. import viewer as viewer_module
        from ..cache import content_key, file_sha256, open_cache

        viewer_source = Path(viewer_module.__file__)
        cache = open_cache(rt.workspace.root, "viewer")
        cache_key = content_key(
            asset_id,
            name,
            selected,
            MAX_VIEW_TRIANGLES,
            json.dumps(revision_signature, separators=(",", ":")),
            file_sha256(viewer_source),
            file_sha256(viewer_source.with_name("viewer_template.html")),
            file_sha256(Path(mesh_module.__file__)),
            file_sha256(Path(preview_module.__file__)),
        )
        cached_viewer = cache.get_json(cache_key)
    except (OSError, ValueError):
        cache = None
        cached_viewer = None
    reused = _restore_viewer(rt, assets.asset_dir(asset_id), cached_viewer)
    if reused is not None:
        return reused
    entries: list[dict[str, Any]] = []
    for item in manifest.get("revisions", []):
        revision = str(item.get("revision") or "")
        if not revision:
            continue
        stl = assets.revision_dir(asset_id, revision) / "model.stl"
        if not stl.is_file():
            continue
        checks = (item.get("build") or {}).get("checks") or {}
        try:
            entries.append(
                entry_from_stl(
                    stl,
                    revision=revision,
                    created_at=str(item.get("created_at") or ""),
                    volume_mm3=checks.get("volume_mm3"),
                )
            )
        except (OSError, ValueError):
            continue
    if not entries:
        return {}
    view_entries = entries_within_budget(entries, selected=selected)
    if not view_entries:
        newest = entries[-1]
        return {
            "viewer_error": (
                f"the newest revision has {int(newest['triangles']):,} triangles; "
                f"the interactive viewer supports at most {MAX_VIEW_TRIANGLES:,}. "
                "Reduce the mesh density (mesh_fit max_triangles) and rebuild."
            )
        }
    omitted = len(entries) - len(view_entries)
    included = {str(entry.get("revision") or "") for entry in view_entries}
    if selected not in included:
        selected = ""
    try:
        info = write_collection_viewer(
            assets.asset_dir(asset_id),
            view_entries,
            title=name or asset_id,
            subtitle=f"{len(view_entries)} revision(s) · interactive 3D",
            name=name,
            selected=selected,
        )
    except (OSError, ValueError) as exc:
        return {"viewer_error": f"{type(exc).__name__}: {exc}"}
    for entry in view_entries:
        legacy_dir = assets.revision_dir(asset_id, entry["revision"])
        if (legacy_dir / "viewer.html").is_file():
            try:
                write_legacy_redirect(legacy_dir, title=name or asset_id)
            except OSError:
                continue
    viewer_file = info.get("alias_path") or info["path"]
    viewer = {
        "viewer_path": rt.workspace.rel(viewer_file),
        "viewer_file": str(viewer_file),
        "viewer_revision": selected or view_entries[-1]["revision"],
        "viewer_revisions": len(view_entries),
        "viewer_triangles": info["triangles"],
        "viewer_bytes": info["bytes"],
    }
    if omitted:
        viewer["viewer_skipped_revisions"] = omitted
    if cache is not None:
        with contextlib.suppress(OSError, ValueError):
            cache.put_json(cache_key, {"viewer": viewer, "sha256": file_sha256(viewer_file)})
            cache.maybe_prune()
    return viewer


def _image_input(raw: str, *, hint: str) -> Path:
    """Resolve and validate a user-supplied external reference image."""

    return validate_external_image(raw, hint=hint, label="image")


def _trim_validation_report(
    report: dict[str, Any], *, drop_evidence: bool = False
) -> dict[str, Any]:
    """Report copy without labels/empty notes the rest of the payload already conveys."""

    view = dict(report)
    view.pop("profile_label", None)
    features = view.get("features_summary")
    if isinstance(features, dict) and not any(features.values()):
        view.pop("features_summary", None)
    dimensions = view.get("dimensions")
    if isinstance(dimensions, list):
        view["dimensions"] = [
            {key: value for key, value in item.items() if not (key == "note" and not value)}
            if isinstance(item, dict)
            else item
            for item in dimensions
        ]
    evidence = view.get("evidence")
    if drop_evidence and isinstance(evidence, dict):
        evidence = dict(evidence)
        for key in ("bbox_mm", "volume_cm3", "triangles"):
            evidence.pop(key, None)
        view["evidence"] = evidence
    return view


def _read_json(path: Path) -> dict[str, Any]:
    """Read a JSON object from ``path``; missing or malformed files read as ``{}``."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def contact_verdict(summary: dict[str, Any]) -> str:
    """Contact-graph summary to pass/warn/fail/needs_evidence verdict."""

    if summary["unknown"]:
        return "needs_evidence"
    if summary["interference"]:
        return "fail"
    if summary["contact"]:
        return "warn"
    return "pass"
