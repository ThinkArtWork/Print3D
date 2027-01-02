"""Local web dashboard for the asset hub — ``print3d asset serve``.

Binds ``127.0.0.1`` only, serves read views from the SQLite catalog, and exposes
explicit loopback actions: export a model (STL, STEP when present, or 3MF built
from the verified STL), start a slice job (with optional target/parameters)
whose record lands in the slice module, send a slice's G-code to a configured
printer (also the reprint path), and manage printers — the loopback UI acts as
the operator for config.json entries and secrets.json printer credentials.
It never renders previews or scans assets on request, and never echoes a
credential value.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
import time
import traceback
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from xml.sax.saxutils import escape as xml_escape

from .. import bambu_connect
from ..assets import AssetStore, validate_asset_id
from ..catalog import IMAGE_MIME
from ..catalog_service import CatalogService
from ..config import PRINTER_SECRET_ROLES, redact
from ..errors import InvalidArgument, NotFound, Print3DError
from ..jobs import sha256_file
from ..preview import load_stl
from ..printer_http import same_origin
from ..printers import printer_credential_role, validate_printer_id
from ..runtime import Runtime
from ..slicer_discovery import normalise_slicer
from ..slicer_options import BUILD_PLATES, INFILL_PATTERNS, MATERIAL_TEMPS, SliceOptions
from ..slicer_profiles import load_preset, resolve_profiles
from ..tools.catalog import dispatch as catalog_dispatch
from ..tools.common import SLICE_OPTION_KEYS

# The dashboard reuses the MCP send/printer implementations verbatim (they own
# the locks, idempotency markers, model/slot checks and confirm strings); only
# the transport differs, so nothing here re-implements a send.
from ..tools.printers import _send_impl as tool_send
from ..tools.printers import printer_remove as tool_printer_remove
from ..tools.printers import printer_save as tool_printer_save
from ..tools.printers import printer_status as tool_printer_status
from ..tools.slicing import dispatch as slice_dispatch
from ..viewer import viewer_alias_path
from ..workspace import Workspace

DEFAULT_PORT = 8765
_LOOPBACK = "127.0.0.1"
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_JSON_TYPE = "application/json; charset=utf-8"
_HTML_TYPE = "text/html; charset=utf-8"
_PNG_TYPE = "image/png"
_EXPORT_MIME = {"stl": "model/stl", "step": "model/step", "3mf": "model/3mf"}
_MAX_JSON_BODY = 64 * 1024
_MAX_DRAIN_BODY = 1024 * 1024  # bounded drain so normal over-limit clients can read the 400
_INITIAL_TOKEN = "__PRINT3D_INITIAL__"
_INITIAL_LIMIT = 60
_REFERENCE_ID_RE = re.compile(r"^r_[A-Za-z0-9_]{6,64}$")
_SLICE_ID_RE = re.compile(r"^s_[A-Za-z0-9_]{6,64}$")
_REVISION_RE = re.compile(r"^v\d{3,}$")
_SLICE_OPTIONS_TTL_S = 30.0
_SLICE_OPTION_STR_KEYS = frozenset({"material", "infill", "strength", "build_plate"})
_MATERIAL_ORDER = ("PLA", "PLA+", "PETG", "ABS", "ASA", "TPU", "PC", "PA", "PA-CF", "NYLON")
_REFERENCE_FIELDS = ("file", "prompt", "provider", "model", "size", "mime")
_SLICE_FIELDS = (
    "asset_id", "revision", "target", "printer_model", "ok", "duration_s", "error",
    "material", "layer_height", "infill_density", "gcode", "estimated_seconds", "total_layers",
)
_PRINT_FIELDS = (
    "printer_id", "slice_id", "asset_id", "revision", "started", "flow_calibrate",
    "filename", "transport", "error", "error_code", "duration_seconds", "finished_at",
)
# The dashboard form offers the four concrete vendor protocols; the generic
# ``http`` adapter stays config.json-only (its declarative endpoint table has
# no simple form equivalent).  Each maps to exactly one credential role.
_DASHBOARD_ADAPTERS = ("bambu_lan", "moonraker", "octoprint", "prusalink")
_CREDENTIAL_FIELD = {
    "bambu_lan": "access_code",
    "moonraker": "api_key",
    "octoprint": "api_key",
    "prusalink": "password",
}

_TEMPLATE = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
if _INITIAL_TOKEN not in _TEMPLATE:  # pragma: no cover - packaging guard
    raise RuntimeError(f"dashboard.html is missing the {_INITIAL_TOKEN} token")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # default 5 drops bursts when the page loads cards/thumbs


class Dashboard:
    """Workspace + CatalogService + loopback HTTP server."""

    def __init__(self, workspace: Workspace | str | Path, *, catalog: Any | None = None) -> None:
        self.workspace = workspace if isinstance(workspace, Workspace) else Workspace(workspace)
        self.service = CatalogService(self.workspace, catalog=catalog) if catalog is not None else CatalogService(self.workspace)
        self._store = AssetStore(self.workspace)
        self.service.reindex()
        self._runtime: Runtime | None = None
        self._runtime_lock = threading.Lock()
        self._slice_opts_cache: tuple[float, dict[str, Any]] | None = None
        self._slice_opts_refreshing = False
        self._reindexed_jobs: set[str] = set()
        self._reindex_lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self, *, port: int = DEFAULT_PORT, host: str = _LOOPBACK) -> Dashboard:
        """Bind the loopback HTTP server and start serving in a daemon thread."""
        if host != _LOOPBACK:
            raise InvalidArgument(
                f"The dashboard binds to {_LOOPBACK} only (got {host!r})",
                hint="Loopback-only is a deliberate red line; remote exposure is not supported.",
            )
        if self._server is not None:
            raise InvalidArgument("Dashboard is already started", hint="Call shutdown() before starting again.")
        self._server = _Server((host, port), _make_handler(self))
        self._thread = threading.Thread(target=self._server.serve_forever, name="print3d-dashboard", daemon=True)
        self._thread.start()
        # Prime the slice-options cache so the first dialog click never waits
        # for the (slow) slicer probes; failures leave the cache empty and the
        # first request builds synchronously as before.
        threading.Thread(target=self._warm_slice_options, name="print3d-slice-opts-warm", daemon=True).start()
        return self

    def wait(self) -> None:
        """Block the calling thread until :meth:`shutdown` stops the server."""
        if self._thread is not None:
            self._thread.join()

    def shutdown(self) -> None:
        """Stop the server thread, drain write work and close the catalog (safe twice)."""
        server, thread, self._server, self._thread = self._server, self._thread, None, None
        if server is not None:
            server.shutdown()
            server.server_close()
            if thread is not None:
                thread.join(timeout=5)
        with self._runtime_lock:
            runtime, self._runtime = self._runtime, None
        if runtime is not None and runtime.runner is not None:
            runtime.runner.shutdown(wait=False)
        self.service.close()

    def __enter__(self) -> Dashboard:
        return self

    def __exit__(self, *exc: object) -> None:
        self.shutdown()

    @property
    def server_address(self) -> tuple[str, int] | None:
        return self._server.server_address if self._server is not None else None

    @property
    def port(self) -> int:
        if self._server is None:
            raise InvalidArgument("Dashboard is not started", hint="Use serve() or Dashboard.start() first.")
        return int(self._server.server_address[1])

    def runtime(self) -> Runtime:
        """Lazily build the tool runtime (config + job runner) used by write actions."""
        with self._runtime_lock:
            if self._runtime is None:
                self._runtime = Runtime.create(workspace=self.workspace)
        return self._runtime

    def export_model(self, asset_id: str, fmt: str = "stl") -> tuple[Path, dict[str, Any]]:
        """Export the latest usable revision as STL, STEP (when built) or 3MF.

        Returns the exported file path under ``exports/`` and its metadata.
        """
        fmt = (fmt or "").strip().lower() if isinstance(fmt, str) else ""
        if fmt not in _EXPORT_MIME:
            raise InvalidArgument(
                f"Unknown export format: {fmt!r}",
                hint="Supported formats: stl, step (if present), 3mf.",
            )
        if fmt in {"stl", "step"}:
            payload = catalog_dispatch(
                self.runtime(), action="export", asset_id=asset_id, artifact=fmt,
                confirm=f"EXPORT {asset_id}",
            )
            return Path(str(payload["path"])), payload

        # 3MF is packaged directly from the verified model.stl (no extra STL copy).
        store = self._store
        manifest = store.load(asset_id)  # validates asset_id; NotFound if unknown
        target = store.latest_revision(manifest)
        if not target:
            raise InvalidArgument(f"Asset {asset_id} has no revisions", hint="Build the model first.")
        store.require_geometry(manifest, target, not_found=True)
        stl = store.revision_dir(asset_id, target) / "model.stl"
        name = str(manifest.get("name") or asset_id)
        destination = self.workspace.safe_path(self.workspace.root / "exports" / f"{name}-{target}.3mf")
        if not self.workspace.rel(destination).startswith("exports/"):
            raise InvalidArgument("Export destination must stay inside workspace exports/")
        preview = self.cached_preview(asset_id, target) or self.latest_model_preview(asset_id)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_3mf(stl, destination, title=name, preview_png=preview)
        destination.chmod(0o644)
        return destination, {
            "asset_id": asset_id,
            "revision": target,
            "artifact": "3mf",
            "path": str(destination),
            "bytes": destination.stat().st_size,
            "sha256": sha256_file(destination),
        }

    def export_formats(self, asset_id: str) -> dict[str, Any]:
        """Available export formats for the latest usable revision (for the drawer UI)."""
        try:
            manifest = self._store.load(asset_id)
        except Print3DError:
            return {"formats": [], "revision": ""}
        target = self._store.latest_revision(manifest)
        if not target:
            return {"formats": [], "revision": ""}
        formats = ["stl", "3mf"] if self._store.has_geometry(manifest, target) else []
        record = self._store.revision_record(manifest, target)
        if "model.step" in (record.get("artifacts") or {}) and (
            self._store.revision_dir(asset_id, target) / "model.step"
        ).is_file():
            formats.insert(1, "step")
        return {"formats": formats, "revision": target}

    def slice_options(self) -> dict[str, Any]:
        """Ready slice targets, preset-derived defaults and option vocabularies.

        Cached for ``_SLICE_OPTIONS_TTL_S``.  Past the TTL the last payload is
        returned immediately while one background thread rebuilds it: the
        rebuild probes every slicer binary (``--help`` subprocesses, roughly a
        second in total and much slower while a slice job is running), and
        that cost must never sit in front of the dashboard's slice dialog.
        Only the very first call with no cached payload builds synchronously;
        :meth:`start` warms the cache eagerly so even that first click is fast.
        """
        with self._runtime_lock:
            cached = self._slice_opts_cache
            if cached is not None:
                if time.monotonic() - cached[0] < _SLICE_OPTIONS_TTL_S:
                    return cached[1]
                if not self._slice_opts_refreshing:
                    self._slice_opts_refreshing = True
                    threading.Thread(
                        target=self._refresh_slice_options,
                        name="print3d-slice-opts-refresh",
                        daemon=True,
                    ).start()
                return cached[1]
        return self._build_slice_options()

    def _refresh_slice_options(self) -> None:
        """Rebuild the options cache in the background; failures keep the last payload."""
        try:
            self._build_slice_options()
        except (Print3DError, OSError, ValueError):
            pass  # stale payload keeps serving; the next request retries
        finally:
            with self._runtime_lock:
                self._slice_opts_refreshing = False

    def _warm_slice_options(self) -> None:
        """Prime the options cache once at startup so the first dialog is instant."""
        with self._runtime_lock:
            if self._slice_opts_cache is not None:
                return
        with contextlib.suppress(Print3DError, OSError, ValueError):
            self._build_slice_options()

    def _build_slice_options(self) -> dict[str, Any]:
        """Probe slicer binaries and preset files; slow, so keep it off the request path."""
        rt = self.runtime()
        capabilities = slice_dispatch(rt, "capabilities")
        raw_targets = [item for item in capabilities.get("targets") or [] if isinstance(item, dict)]
        targets = []
        for item in raw_targets:
            name = str(item.get("name") or "")
            slicer = str(item.get("slicer") or "")
            problems = item.get("problems") if isinstance(item.get("problems"), list) else []
            targets.append({
                "name": name,
                "printer_model": item.get("printer_model") or "",
                "slicer": slicer,
                "ready": bool(item.get("ready")),
                "problems": [str(p) for p in problems][:3],
                "bed_mm": item.get("bed_mm"),
                "overrides_supported": normalise_slicer(slicer) != "prusaslicer",
                "defaults": _target_preset_defaults(rt, name) if item.get("ready") else {},
            })
        materials = [m for m in _MATERIAL_ORDER if m in MATERIAL_TEMPS]
        materials.extend(sorted(m for m in MATERIAL_TEMPS if m not in materials))
        payload = {
            "ok": True,
            "targets": targets,
            "materials": [{"id": m, "nozzle_temp": MATERIAL_TEMPS[m][0], "bed_temp": MATERIAL_TEMPS[m][1]} for m in materials],
            "infill_patterns": sorted(INFILL_PATTERNS),
            "build_plates": capabilities.get("build_plates") or [
                {"id": key, "label": value["label"]} for key, value in BUILD_PLATES.items()
            ],
        }
        with self._runtime_lock:
            self._slice_opts_cache = (time.monotonic(), payload)
        return payload

    def start_slice(
        self,
        asset_id: str,
        target: str = "",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Slice the asset's latest usable revision with a ready target and validated options."""
        cleaned = _clean_slice_options(options)
        rt = self.runtime()
        with self._runtime_lock:
            cached = self._slice_opts_cache
        targets: list[dict[str, Any]] | None = None
        if cached is not None and time.monotonic() - cached[0] < _SLICE_OPTIONS_TTL_S:
            cached_targets = cached[1].get("targets")
            if isinstance(cached_targets, list):
                targets = [item for item in cached_targets if isinstance(item, dict)]
        # The slice dialog just fetched these options; reuse them while fresh
        # instead of probing every slicer a second time.  A missing/stale cache
        # or a target that is not listed ready falls back to the live probe so
        # newly added targets work and the error stays precise.
        chosen = _pick_slice_target(targets, target) if targets is not None else None
        if chosen is None:
            capabilities = slice_dispatch(rt, "capabilities")
            targets = [item for item in capabilities.get("targets") or [] if isinstance(item, dict)]
            chosen = _pick_slice_target(targets, target)
            if chosen is None:
                if target:
                    raise InvalidArgument(
                        f"Slice target is not ready: {target!r}",
                        hint="Check `print3d capabilities` or configure targets.<name> in config.json.",
                    )
                problems = [str(problem) for item in targets for problem in (item.get("problems") or [])]
                raise InvalidArgument(
                    "No ready slicing target is configured",
                    hint="; ".join(problems) or "Add targets.<name> to config.json with slicer, printer_model and presets.",
                )
        name = str(chosen["name"])
        return slice_dispatch(
            rt, action="run", asset_id=asset_id, target=name, options=cleaned,
            confirm=f"SLICE {asset_id} {name}",
        )

    # -- printers -----------------------------------------------------------

    def printers(self) -> list[dict[str, Any]]:
        """Configured printers with credential status; never the values."""
        rt = self.runtime()
        out: list[dict[str, Any]] = []
        for entry in rt.loaded.config.printers:
            role = printer_credential_role(entry)
            out.append({
                "id": entry.id,
                "model": entry.model or "",
                "adapter": (entry.adapter or "").lower(),
                "base_url": entry.base_url or "",
                "serial": entry.serial or "",
                "username": entry.username or "",
                "enabled": bool(entry.enabled),
                "credential_role": role,
                "credential_source": rt.secrets.printer_secret_source(entry.id, role) if role else None,
            })
        return out

    def printer_status(self, printer_id: str) -> dict[str, Any]:
        """Live status for one printer; offline/unreachable degrades to ``ok: false``."""
        validate_printer_id(printer_id)
        rt = self.runtime()
        try:
            payload = tool_printer_status(rt, printer_id)
        except Print3DError as exc:
            error = exc.to_dict()
        except Exception as exc:  # a third-party adapter may raise anything
            error = {
                "code": "adapter_unavailable",
                "message": str(exc) or exc.__class__.__name__,
                "hint": None,
            }
        else:
            return {"id": printer_id, "ok": True, "state": payload.get("state") or {}}
        secrets = [rt.secrets.printer_secret(printer_id, role) for role in PRINTER_SECRET_ROLES]
        return {"id": printer_id, "ok": False, "error": _redact_secrets(error, secrets)}

    def save_printer(self, body: dict[str, Any]) -> dict[str, Any]:
        """Add or update one printer from the dashboard form (the loopback operator UI).

        Validation, the confirm ritual and the credential-origin guard stay in
        ``printer_save``; this wrapper only maps the form onto it and writes the
        credential into secrets.json (the sole secret write the dashboard does).
        """
        rt = self.runtime()
        printer_id = _require_printer_id(body)
        validate_printer_id(printer_id)
        adapter = str(body.get("adapter") or "").strip().lower()
        if adapter not in _DASHBOARD_ADAPTERS:
            raise InvalidArgument(
                f"Unknown printer brand: {adapter or '(none)'}",
                hint=f"Supported brands: {', '.join(_DASHBOARD_ADAPTERS)}.",
            )
        raw_base_url = body.get("base_url")
        if raw_base_url is not None and not isinstance(raw_base_url, str):
            raise InvalidArgument("base_url must be a string")
        base_url = (raw_base_url or "").strip()
        if not base_url:
            raise InvalidArgument(
                "Printer address (base_url) is required",
                hint="Example: http://192.168.1.50:7125 (Moonraker) or http://192.168.1.50 (OctoPrint).",
            )
        enabled = body.get("enabled")
        if enabled is not None and not isinstance(enabled, bool):
            raise InvalidArgument("enabled must be a boolean")
        role = _CREDENTIAL_FIELD[adapter]
        raw_credential = body.get(role)
        if raw_credential is not None and not isinstance(raw_credential, str):
            raise InvalidArgument(f"{role} must be a string")
        credential = (raw_credential or "").strip()
        current = next((item for item in rt.loaded.config.printers if item.id == printer_id), None)
        if credential and rt.secrets.printer_secret_source(printer_id, role) == "env":
            raise InvalidArgument(
                f"Printer {printer_id} already takes its {role} from the environment",
                hint="Change or unset the PRINT3D_PRINTER_* variable; a file entry would be shadowed by it.",
            )
        if current is not None and current.base_url and not same_origin(current.base_url, base_url):
            # The credential is bound to its origin: an address change must carry
            # a fresh one, which replaces the stored file entry on success.
            # Environment credentials are the operator's own and simply follow
            # the address the operator just chose here.
            if _has_file_secret(rt.secrets, printer_id) and not credential:
                raise InvalidArgument(
                    f"Printer {printer_id} has a stored credential; changing its address requires re-entering the credential",
                    hint="Enter the access code / password / API key again, or keep the current address.",
                )
        elif current is None and _has_file_secret(rt.secrets, printer_id) and not credential:
            # remove -> re-add: the old file credential is orphaned; require a fresh one.
            raise InvalidArgument(
                f"Printer {printer_id} still has credentials in secrets.json from a previous configuration",
                hint="Enter the credential again, or remove the entry from secrets.json as the operator.",
            )
        # Stored file credentials are bound to the configured origin.  Drop the
        # whole file entry *before* an origin change / re-add so a failed
        # secrets write can never pair an old secret with the new origin.
        moved = current is None or not current.base_url or not same_origin(current.base_url, base_url)
        if moved:
            _clear_file_secrets(rt.secrets, printer_id)
        tool_printer_save(
            rt,
            printer_id,
            f"SAVE PRINTER {printer_id}",
            adapter=adapter,
            base_url=base_url,
            model=str(body.get("model") or "").strip(),
            serial=str(body.get("serial") or "").strip(),
            username=str(body.get("username") or "").strip(),
            enabled=enabled if isinstance(enabled, bool) else None,
            operator=True,
        )
        if credential:
            rt.secrets.set_printer_secret(printer_id, role, credential)
        saved = next((item for item in rt.loaded.config.printers if item.id == printer_id), None)
        return {
            "ok": True,
            "printer": {
                "id": printer_id,
                "adapter": adapter,
                "base_url": base_url,
                "model": (saved.model if saved else "") or "",
                "serial": (saved.serial if saved else "") or "",
                "username": (saved.username if saved else "") or "",
                "enabled": bool(saved.enabled) if saved else True,
                "credential_role": role,
                "credential_source": rt.secrets.printer_secret_source(printer_id, role),
            },
        }

    def remove_printer(self, printer_id: str) -> dict[str, Any]:
        """Delete one printer; the loopback UI also drops its orphaned file credential."""
        rt = self.runtime()
        validate_printer_id(printer_id)
        if any(item.id == printer_id for item in rt.loaded.config.printers):
            # Drop the file credential before the config write: a failed removal
            # then leaves a printer needing its credential re-entered, never an
            # orphaned secret that could bind to a later origin.
            _clear_file_secrets(rt.secrets, printer_id)
        tool_printer_remove(rt, printer_id, f"REMOVE PRINTER {printer_id}")
        return {"ok": True, "printer_id": printer_id}

    def send_slice(self, slice_id: str, printer_id: str, *, force: bool = False) -> dict[str, Any]:
        """Send one slice's G-code to a printer; returns the job the UI polls.

        ``force`` is the reprint path: it skips only the idempotency marker's
        "already submitted" answer.  Locks, model/slot checks and the live
        printer-state preflight all still run inside the shared implementation.
        """
        rt = self.runtime()
        if not rt.loaded.config.printers:
            raise InvalidArgument(
                "No printer is configured yet",
                hint="Add a printer first: dashboard top bar > Printers > Add.",
            )
        result = tool_send(
            rt, slice_id, printer_id, f"PRINT {printer_id} {slice_id}", True, False, force=force
        )
        if result.get("ok") is False:
            raise _error_from_payload(result.get("error") or {})
        return {
            "ok": True,
            "job_id": result.get("job_id"),
            "printer_id": result.get("printer_id"),
            "slice_id": result.get("slice_id"),
            "duplicate": bool(result.get("duplicate")),
        }

    def latest_model_preview(self, asset_id: str) -> Path | None:
        """Cached PNG for the model's latest indexed revision (never renders)."""
        validate_asset_id(asset_id)
        entity = self.service.catalog.get(asset_id)
        if entity is None or entity.get("type") != "model":
            return None
        revisions = (entity.get("meta") or {}).get("revisions") or []
        last = revisions[-1] if revisions and isinstance(revisions[-1], dict) else {}
        revision = str(last.get("revision") or "")
        return self.cached_preview(asset_id, revision) if _REVISION_RE.fullmatch(revision) else None

    def cached_preview(self, asset_id: str, revision: str) -> Path | None:
        """Locate a cached PNG for the exact revision across preview writers; never render.

        Both ``asset_id`` and ``revision`` are strict-validated here (no glob/path metacharacters).
        Matches CLI default ``<id>_<rev>.png``, MCP raster ``<id>_<rev>_<digest>_WxH_<views>.png``
        and Blender subdirs ``<id>_<rev>_<digest>_render_<key>/render_<view>.png``; prefers ``iso``.
        """
        validate_asset_id(asset_id)
        if not _REVISION_RE.fullmatch(revision):
            return None
        previews = self.workspace.root / "cache" / "previews"
        exact = previews / f"{asset_id}_{revision}.png"
        if exact.is_file():
            return exact
        prefix = f"{asset_id}_{revision}"
        flat_re = re.compile(
            rf"{re.escape(asset_id)}_{re.escape(revision)}_[0-9a-f]{{8}}_\d+x\d+_[a-z0-9-]+\.png"
        )
        render_re = re.compile(
            rf"{re.escape(asset_id)}_{re.escape(revision)}_[0-9a-f]{{8}}_render_[0-9a-f]{{10}}"
        )
        flat = sorted(
            (p for p in previews.glob(f"{prefix}_*.png") if p.is_file() and flat_re.fullmatch(p.name)),
            key=lambda p: ("iso" not in p.stem, p.name),
        )
        if flat:
            return flat[0]
        for render_dir in sorted(previews.glob(f"{prefix}_*_render_*")):
            if not render_dir.is_dir() or not render_re.fullmatch(render_dir.name):
                continue
            iso = render_dir / "render_iso.png"
            if iso.is_file():
                return iso
            inside = sorted(p for p in render_dir.glob("render_*.png") if p.is_file())
            if inside:
                return inside[0]
        return None

    def slice_thumbnail(self, slice_id: str) -> Path:
        """Cached preview of the slice's source model (sliced revision first, else model's latest)."""
        if not _SLICE_ID_RE.fullmatch(slice_id):
            raise InvalidArgument(
                f"Invalid slice id: {slice_id!r}", hint="Slice ids look like s_<timestamp>_<suffix>."
            )
        entity = self.service.catalog.get(slice_id)
        if entity is None or entity.get("type") != "slice":
            raise NotFound(f"Unknown slice: {slice_id}", hint="Run asset_reindex to refresh the index.")
        meta = entity.get("meta") or {}
        model_id = meta.get("asset_id")
        if not isinstance(model_id, str):
            raise NotFound(f"Slice {slice_id} has no source model", hint="Re-index the workspace.")
        revision = meta.get("revision")
        candidate = (
            self.cached_preview(model_id, revision)
            if isinstance(revision, str) and _REVISION_RE.fullmatch(revision)
            else None
        )
        if candidate is None:
            candidate = self.latest_model_preview(model_id)
        if candidate is None:
            raise NotFound(
                f"No cached preview for model {model_id}", hint="Run preview first (CLI or model_preview)."
            )
        return candidate

    def job_view(self, job_id: str) -> dict[str, Any]:
        """Return a small job view; a finished slice/print job re-indexes once so those modules are current."""
        job = self.runtime().store.load(job_id)
        if job.is_terminal and job.kind in ("slice.run", "print.send"):
            with self._reindex_lock:
                if job_id not in self._reindexed_jobs:
                    self.service.reindex()
                    self._reindexed_jobs.add(job_id)
        return {
            "job_id": job.id,
            "kind": job.kind,
            "state": job.state,
            "error": job.error,
            "message": job.message,
            "slice_id": (job.result or {}).get("slice_id"),
            "printer_id": (job.result or {}).get("printer_id") or (job.params or {}).get("printer_id"),
        }


def serve(workspace: Workspace | str | Path, *, port: int = DEFAULT_PORT, host: str = _LOOPBACK) -> Dashboard:
    """Index ``workspace`` and start the dashboard; returns a handle."""
    dashboard = Dashboard(workspace)
    try:
        return dashboard.start(port=port, host=host)
    except Exception:
        dashboard.shutdown()
        raise


def _make_handler(dashboard: Dashboard) -> type[BaseHTTPRequestHandler]:
    class _Bound(_DashboardHandler):
        pass
    _Bound.dashboard = dashboard  # type: ignore[attr-defined]
    return _Bound


def _fail_envelope(message: str, *, code: str, hint: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "hint": hint}}


class _DashboardHandler(BaseHTTPRequestHandler):
    dashboard: Dashboard
    server_version = "Print3D-Dashboard"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def version_string(self) -> str:
        return self.server_version

    def log_message(self, fmt: str, *args: Any) -> None:
        """Skip per-thumbnail access-log I/O on stderr."""

    def do_GET(self) -> None:
        self._dispatch(head_only=False)

    def do_HEAD(self) -> None:
        self._dispatch(head_only=True)

    def _method_not_allowed(self) -> None:
        if not self._discard_body():
            # The unread request body must not be parsed as the next request.
            self.close_connection = True
        self._respond(
            405, _JSON_TYPE,
            _json_bytes(_fail_envelope(
                f"{self.command} is not allowed", code="method_not_allowed",
                hint=(
                    "Only POST /api/export, /api/slice, /api/send, /api/printer-save and "
                    "/api/printer-remove accept writes; other routes are GET/HEAD."
                ),
            )),
            extra_headers={"Allow": "GET, HEAD"},
        )

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _method_not_allowed

    def do_POST(self) -> None:
        if not self._valid_host():
            return
        if not self._origin_allowed():
            return
        path = urlparse(self.path).path
        try:
            if path == "/api/export":
                self._post_export()
            elif path == "/api/slice":
                self._post_slice()
            elif path == "/api/printer-save":
                self._post_printer_save()
            elif path == "/api/printer-remove":
                self._post_printer_remove()
            elif path == "/api/send":
                self._post_send()
            else:
                self._method_not_allowed()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Print3DError as exc:
            self.close_connection = True
            self._send_error(exc)
        except Exception:
            self.close_connection = True
            traceback.print_exc()
            self._send_internal_error()

    def _valid_host(self, *, head_only: bool = False) -> bool:
        if _host_allowed(self.headers.get("Host")):
            return True
        complete = self._discard_body()
        if self.command not in {"GET", "HEAD"} or not complete:
            self.close_connection = True
        self._respond(403, _JSON_TYPE, _json_bytes(_fail_envelope(
            "Host not allowed",
            code="forbidden_host",
            hint="Open the dashboard via http://127.0.0.1:<port>/ or http://localhost:<port>/.",
        )), head_only=head_only)
        return False

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        parsed = urlparse(origin)
        host = (self.headers.get("Host") or "").strip().lower()
        if parsed.scheme != "http" or parsed.hostname not in _LOCAL_HOSTS or parsed.netloc.lower() != host:
            self._discard_body()  # bounded drain so the 403 reaches Windows clients before close
            self.close_connection = True
            self._respond(403, _JSON_TYPE, _json_bytes(_fail_envelope(
                "Cross-origin writes are not allowed",
                code="forbidden_origin",
                hint="Call the dashboard from its own http://127.0.0.1:<port>/ page.",
            )))
            return False
        return True

    def _drain_body(self, length: int) -> None:
        """Discard a bounded request body before closing, so Windows does not reset the reply."""
        remaining = min(max(length, 0), _MAX_DRAIN_BODY)
        if remaining <= 0:
            return
        previous = self.connection.gettimeout()
        try:
            self.connection.settimeout(2.0)
            while remaining > 0:
                chunk = self.rfile.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                self.connection.settimeout(previous)

    def _discard_body(self) -> bool:
        """Drain the request body; returns False when it cannot be fully consumed.

        Reading the body before replying keeps Windows from resetting the
        socket (and losing the error response) while unread bytes remain.
        """
        if (self.headers.get("Transfer-Encoding") or "").strip():
            return False
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return False
        if length <= 0:
            return length == 0
        self._drain_body(length)
        return length <= _MAX_DRAIN_BODY

    def _read_json_body(self) -> dict[str, Any]:
        if (self.headers.get("Transfer-Encoding") or "").strip():
            self.close_connection = True
            raise InvalidArgument(
                "Transfer-Encoding is not supported",
                hint="Send the JSON body with a Content-Length header.",
            )
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._discard_body()
            self.close_connection = True
            raise InvalidArgument(
                "Content-Type must be application/json",
                hint='Send a JSON object, for example {"id": "a_<timestamp>_<suffix>"}.',
            )
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self.close_connection = True
            raise InvalidArgument("Invalid Content-Length header") from None
        if length <= 0:
            self.close_connection = True
            raise InvalidArgument("Request body must not be empty", hint='Send {"id": "<asset_id>"}.')
        if length > _MAX_JSON_BODY:
            self._drain_body(length)
            self.close_connection = True
            raise InvalidArgument(
                "Request body is too large",
                hint=f"Send only {{\"id\": \"<asset_id>\"}} (max {_MAX_JSON_BODY} bytes).",
            )
        try:
            payload = json.loads(self.rfile.read(length))
        except (UnicodeDecodeError, ValueError):
            raise InvalidArgument("Request body must be valid JSON", hint='Send {"id": "<asset_id>"}.') from None
        if not isinstance(payload, dict):
            raise InvalidArgument("Request body must be a JSON object", hint='Send {"id": "<asset_id>"}.')
        return payload

    def _post_export(self) -> None:
        payload = self._read_json_body()
        asset_id = _require_asset_id(payload)
        fmt = payload.get("format", "stl")
        if not isinstance(fmt, str):
            raise InvalidArgument("format must be a string", hint="Use one of stl, step, 3mf.")
        fmt = fmt.strip().lower()
        path, result = self.dashboard.export_model(asset_id, fmt)
        self._respond(200, _EXPORT_MIME[fmt], path.read_bytes(), extra_headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(path.name)}",
            "X-Export-Revision": str(result.get("revision") or ""),
            "X-Export-Sha256": str(result.get("sha256") or ""),
        })

    def _post_slice(self) -> None:
        payload = self._read_json_body()
        asset_id = _require_asset_id(payload)
        target = payload.get("target", "")
        if not isinstance(target, str):
            raise InvalidArgument("target must be a string", hint="Omit target to use the first ready slice target.")
        result = self.dashboard.start_slice(asset_id, target.strip(), payload.get("options"))
        self._respond(200, _JSON_TYPE, _json_bytes({
            "ok": True,
            "job_id": result["job_id"],
            "slice_id": result["slice_id"],
            "target": result.get("target"),
            "printer_model": result.get("printer_model"),
        }))

    def _post_printer_save(self) -> None:
        payload = self._read_json_body()
        self._respond(200, _JSON_TYPE, _json_bytes(self.dashboard.save_printer(payload)))

    def _post_printer_remove(self) -> None:
        payload = self._read_json_body()
        printer_id = payload.get("id")
        if not isinstance(printer_id, str) or not printer_id.strip():
            raise InvalidArgument(
                "Missing required field: id", hint='Send {"id": "<printer_id>"}.',
            )
        self._respond(200, _JSON_TYPE, _json_bytes(self.dashboard.remove_printer(printer_id.strip())))

    def _post_send(self) -> None:
        payload = self._read_json_body()
        slice_id = payload.get("slice_id")
        printer_id = payload.get("printer_id")
        if not isinstance(slice_id, str) or not slice_id.strip():
            raise InvalidArgument(
                "Missing required field: slice_id",
                hint='Send {"slice_id": "s_<timestamp>_<suffix>", "printer_id": "<id>"}.',
            )
        if not isinstance(printer_id, str) or not printer_id.strip():
            raise InvalidArgument(
                "Missing required field: printer_id",
                hint="Pick a printer in the dashboard, or send its id.",
            )
        force = payload.get("force", False)
        if not isinstance(force, bool):
            raise InvalidArgument("force must be a boolean", hint="Pass true only for an explicit reprint.")
        result = self.dashboard.send_slice(slice_id.strip(), printer_id.strip(), force=force)
        self._respond(200, _JSON_TYPE, _json_bytes(result))

    def _send_error(self, exc: Print3DError, *, head_only: bool = False) -> None:
        status = 404 if isinstance(exc, NotFound) else 400 if isinstance(exc, InvalidArgument) else 500
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self._respond(status, _JSON_TYPE, _json_bytes({"ok": False, "error": exc.to_dict()}), head_only=head_only)

    def _send_internal_error(self, *, head_only: bool = False) -> None:
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self._respond(500, _JSON_TYPE, _json_bytes(_fail_envelope(
                "internal error", code="internal_error", hint="See the dashboard console for the traceback."
            )), head_only=head_only)

    def _dispatch(self, *, head_only: bool) -> None:
        if not self._valid_host(head_only=head_only):
            return
        url = urlparse(self.path)
        path, query = url.path, url.query
        try:
            if path == "/":
                self._respond(200, _HTML_TYPE, self._render_index(), head_only=head_only)
            elif path == "/api/search":
                self._respond(200, _JSON_TYPE, _json_bytes(self.dashboard.service.search(**_search_args(query))), head_only=head_only)
            elif path == "/api/facets":
                self._respond(200, _JSON_TYPE, _json_bytes(self.dashboard.service.facets(type_=_query_type(query))), head_only=head_only)
            elif path == "/api/detail":
                entity_id = _query_first(query, "id")
                if not entity_id:
                    raise InvalidArgument("Missing required parameter: id", hint="Example: /api/detail?id=a_...")
                self._respond(200, _JSON_TYPE, _json_bytes(_web_detail(self.dashboard, entity_id)), head_only=head_only)
            elif path == "/api/job":
                job_id = _query_first(query, "id")
                if not job_id:
                    raise InvalidArgument("Missing required parameter: id", hint="Example: /api/job?id=j_...")
                self._respond(200, _JSON_TYPE, _json_bytes({"ok": True, "job": self.dashboard.job_view(job_id)}), head_only=head_only)
            elif path == "/api/slice/options":
                self._respond(200, _JSON_TYPE, _json_bytes(self.dashboard.slice_options()), head_only=head_only)
            elif path == "/api/printers":
                self._respond(200, _JSON_TYPE, _json_bytes({
                    "ok": True,
                    "printers": self.dashboard.printers(),
                    "bambu_connect_installed": bambu_connect.is_installed(),
                }), head_only=head_only)
            elif path == "/api/printer-status":
                printer_id = _query_first(query, "id")
                if not printer_id:
                    raise InvalidArgument("Missing required parameter: id", hint="Example: /api/printer-status?id=a1")
                self._respond(200, _JSON_TYPE, _json_bytes({"ok": True, "status": self.dashboard.printer_status(printer_id)}), head_only=head_only)
            elif path.startswith("/thumb/"):
                self._send_thumbnail(path.removeprefix("/thumb/"), head_only)
            elif path.startswith("/viewer/"):
                self._send_viewer(path.removeprefix("/viewer/"), head_only)
            else:
                raise NotFound(
                    f"No such route: {path}",
                    hint=(
                        "Serves /, /api/search, /api/facets, /api/detail, /api/job, /api/slice/options, "
                        "/api/printers, /api/printer-status, /thumb/<id>, /viewer/<id>; "
                        "POST /api/export, /api/slice, /api/send, /api/printer-save, /api/printer-remove."
                    ),
                )
        except Print3DError as exc:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self._send_error(exc, head_only=head_only)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self._send_internal_error(head_only=head_only)

    def _render_index(self) -> bytes:
        service = self.dashboard.service
        initial = {"search": service.search(limit=_INITIAL_LIMIT), "facets": service.facets()}
        # Escaping every "<" keeps "</script>" and "<!--<script>" inert in the inline JSON.
        payload = json.dumps(initial, ensure_ascii=False).replace("<", "\\u003c")
        return _TEMPLATE.replace(_INITIAL_TOKEN, payload).encode("utf-8")

    def _send_thumbnail(self, entity_id: str, head_only: bool) -> None:
        if entity_id.startswith("r_"):
            self._send_reference_image(entity_id, head_only)
            return
        if entity_id.startswith("s_"):
            candidate = self.dashboard.slice_thumbnail(entity_id)
        else:
            validate_asset_id(entity_id)
            candidate = self.dashboard.latest_model_preview(entity_id)
            if candidate is None:
                raise NotFound(f"No cached preview for {entity_id}", hint="Run preview first (CLI or model_preview).")
        self._respond(200, _PNG_TYPE, candidate.read_bytes(), head_only=head_only, cache="no-cache")

    def _send_reference_image(self, entity_id: str, head_only: bool) -> None:
        if not _REFERENCE_ID_RE.fullmatch(entity_id):
            raise InvalidArgument(
                f"Invalid reference id: {entity_id!r}", hint="Reference ids look like r_<timestamp>_<suffix>."
            )
        entity = self.dashboard.service.catalog.get(entity_id)
        if entity is None or entity.get("type") != "reference":
            raise NotFound(f"Unknown reference image: {entity_id}", hint="Run asset_reindex to refresh the index.")
        meta = entity.get("meta") or {}
        file = meta.get("file")
        if not isinstance(file, str) or not file or Path(file).name != file or "\\" in file or file in {".", ".."}:
            raise NotFound(f"No image for reference {entity_id}", hint="Re-import the reference image.")
        directory = self.dashboard.workspace.references_dir / entity_id
        candidate = directory / file
        mime = IMAGE_MIME.get(candidate.suffix.lower())
        if (
            mime is None or not candidate.is_file()
            or candidate.resolve().parent != directory.resolve()
        ):
            raise NotFound(f"No image for reference {entity_id}", hint="Re-import the reference image.")
        self._respond(200, mime, candidate.read_bytes(), head_only=head_only, cache="no-cache")

    def _send_viewer(self, asset_id: str, head_only: bool) -> None:
        validate_asset_id(asset_id)
        entity = self.dashboard.service.catalog.get(asset_id)
        directory = self.dashboard._store.asset_dir(asset_id)
        path = viewer_alias_path(directory, name=str((entity or {}).get("name") or ""), asset_id=asset_id)
        if not directory.is_dir() or not path.is_file():
            raise NotFound(f"No viewer generated for {asset_id}", hint="Run `print3d view <asset_id>` first.")
        self._respond(200, _HTML_TYPE, path.read_bytes(), head_only=head_only)

    def _respond(self, status: int, content_type: str, body: bytes, *, head_only: bool = False,
                 extra_headers: dict[str, str] | None = None, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        headers = dict(extra_headers or {})
        # Write-path validation errors set close_connection (the request body may
        # be unread). HTTP/1.1 defaults to keep-alive, so tell pooled clients the
        # connection is ending instead of letting them reuse a closing socket.
        if self.close_connection and not any(key.lower() == "connection" for key in headers):
            headers["Connection"] = "close"
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _host_allowed(value: str | None) -> bool:
    """Only loopback Host headers reach the dashboard (blocks DNS rebinding)."""
    host = (value or "").strip().lower()
    name, sep, port = host.partition(":")
    if name not in {"127.0.0.1", "localhost"}:
        return False
    return not sep or (port.isdigit() and 0 <= int(port) <= 65535)


def _require_asset_id(payload: dict[str, Any]) -> str:
    asset_id = payload.get("id")
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise InvalidArgument("Missing required field: id", hint='Send {"id": "a_<timestamp>_<suffix>"}.')
    return asset_id.strip()


def _require_printer_id(payload: dict[str, Any]) -> str:
    printer_id = payload.get("id")
    if not isinstance(printer_id, str) or not printer_id.strip():
        raise InvalidArgument(
            "Missing required field: id",
            hint='Send {"id": "<printer_id>", "adapter": "bambu_lan", "base_url": "http://..."}',
        )
    return printer_id.strip()


def _clear_file_secrets(secrets: Any, printer_id: str) -> None:
    """Remove the whole ``printers.<id>`` entry from secrets.json (env is untouched)."""
    secrets.clear_printer_secrets(printer_id)


def _has_file_secret(secrets: Any, printer_id: str) -> bool:
    """Whether secrets.json (not the environment) holds a credential for *printer_id*."""
    return any(
        secrets.printer_secret_source(printer_id, role) == "secrets" for role in PRINTER_SECRET_ROLES
    )


def _error_from_payload(payload: dict[str, Any]) -> Print3DError:
    """Rebuild a typed error from a tool envelope so :meth:`_send_error` maps it."""
    message = str(payload.get("message") or "printer action failed")
    hint = payload.get("hint") if isinstance(payload.get("hint"), str) else None
    details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
    code = str(payload.get("code") or "")
    if code == "not_found":
        return NotFound(message, hint=hint, details=details)
    if code == "invalid_argument":
        return InvalidArgument(message, hint=hint, details=details)
    try:
        return Print3DError(message, hint=hint, details=details, code=code or None)
    except ValueError:
        return Print3DError(message, hint=hint, details=details)


def _redact_secrets(value: Any, secrets: list[str | None]) -> Any:
    """Mask known printer credentials in an error envelope before it reaches the page."""
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, dict):
        return {key: _redact_secrets(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_secrets(item, secrets) for item in value]
    return value


def _web_detail(dashboard: Dashboard, entity_id: str) -> dict[str, Any]:
    """Project entity detail to what the drawer renders, dropping path/build logs."""
    service = dashboard.service
    data = service.detail(entity_id)
    entity = data["entity"]
    meta = entity.get("meta") or {}
    entity_type = entity.get("type") or "model"
    slim = {key: entity[key] for key in ("id", "name", "status", "tags", "created_at", "updated_at", "type") if key in entity}
    if entity_type == "model":
        revisions: list[dict[str, Any]] = []
        for row in meta.get("revisions") or []:
            if not isinstance(row, dict):
                continue
            item = {key: row[key] for key in ("revision", "created_at", "status", "prompt", "model", "modeler", "checks") if key in row}
            if isinstance(item.get("checks"), dict):
                item["checks"] = dict(list(item["checks"].items())[:4])
            revisions.append(item)
        export_info = dashboard.export_formats(entity_id)
        slim["meta"] = {
            "kind": meta.get("kind"), "revisions": revisions,
            "export_formats": export_info["formats"], "export_revision": export_info["revision"],
        }
    else:
        fields = {"reference": _REFERENCE_FIELDS, "slice": _SLICE_FIELDS, "print": _PRINT_FIELDS}.get(entity_type, ())
        slim["meta"] = {key: meta.get(key) for key in ("kind", *fields) if key in meta}
        for key in ("bytes", "sha256"):
            if entity.get(key) is not None:
                slim[key] = entity[key]
    return {"entity": slim, "provenance": data["provenance"], "related": service.relations(entity_id)}


def _write_3mf(stl_path: Path, destination: Path, *, title: str, preview_png: Path | None) -> None:
    """Package a binary/ASCII STL into a minimal standard 3MF (millimetre units).

    Writes ``[Content_Types].xml``, ``_rels/.rels`` and ``3D/3dmodel.model`` (plus the
    cached model preview as ``Metadata/thumbnail.png`` when available) atomically.
    Uses no lxml/trimesh-3mf dependency so core installs work out of the box.
    """
    import numpy as np

    triangles = load_stl(stl_path)
    vertices, inverse = np.unique(np.round(triangles.reshape(-1, 3), 5), axis=0, return_inverse=True)
    faces = inverse.reshape(-1, 3)
    vert_xml = "".join(f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in vertices.tolist())
    tri_xml = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces.tolist())
    safe_title = xml_escape(title)
    safe_attr = xml_escape(title, {'"': "&quot;"})
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Title">{safe_title}</metadata><metadata name="Application">Print3D</metadata>'
        f'<resources><object id="1" type="model" name="{safe_attr}"><mesh>'
        f"<vertices>{vert_xml}</vertices><triangles>{tri_xml}</triangles>"
        '</mesh></object></resources><build><item objectid="1"/></build></model>'
    ).encode()
    png_bytes = preview_png.read_bytes() if preview_png is not None and preview_png.is_file() else None
    types_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        + ('<Default Extension="png" ContentType="image/png"/>' if png_bytes else "")
        + "</Types>"
    ).encode()
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        + (
            '<Relationship Target="/Metadata/thumbnail.png" Id="rel1" '
            'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>'
            if png_bytes else ""
        )
        + "</Relationships>"
    ).encode()

    tmp = destination.with_name(f"{destination.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", types_xml)
            zf.writestr("_rels/.rels", rels_xml)
            zf.writestr("3D/3dmodel.model", model_xml)
            if png_bytes is not None:
                zf.writestr("Metadata/thumbnail.png", png_bytes)
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)


def _pick_slice_target(targets: list[dict[str, Any]], target: str) -> dict[str, Any] | None:
    """First ready target (or the named one) from a capabilities/options target list."""
    ready = [item for item in targets if item.get("ready")]
    if target:
        return next((item for item in ready if item.get("name") == target), None)
    return ready[0] if ready else None


def _clean_slice_options(raw: Any) -> dict[str, Any] | None:
    """Validate web slice overrides at the HTTP boundary (keys, types and ranges)."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise InvalidArgument("options must be an object", hint="Pass an object of slice parameter overrides.")
    unknown = sorted(str(k) for k in set(raw) - SLICE_OPTION_KEYS)
    if unknown:
        raise InvalidArgument(
            f"Unknown slice options: {', '.join(unknown)}",
            hint=f"Allowed options: {', '.join(sorted(SLICE_OPTION_KEYS))}.",
        )
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if value is None or value == "":
            continue
        if key in _SLICE_OPTION_STR_KEYS:
            if not isinstance(value, str):
                raise InvalidArgument(f"{key} must be a string")
            value = value.strip()
            if not value:
                continue
        elif key == "arc_fitting":
            if not isinstance(value, bool):
                raise InvalidArgument("arc_fitting must be a boolean")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidArgument(f"{key} must be a number")
            if isinstance(value, float):
                if not math.isfinite(value):
                    raise InvalidArgument(f"{key} must be finite")
            elif value.bit_length() > 64:
                # isfinite()/float() would raise OverflowError on huge JSON ints.
                raise InvalidArgument(f"{key} is out of range")
        cleaned[key] = value
    if not cleaned:
        return None
    SliceOptions(**cleaned).resolved()  # range/vocabulary check -> InvalidArgument before job submit
    return cleaned


def _opt_num(value: Any) -> int | float | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().rstrip("%").strip()
        if not value:
            return None
    if not isinstance(value, (int, float, str)):
        return None
    try:
        num = float(value)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(num):
        return None
    return int(num) if num.is_integer() else num


def _opt_str(value: Any, *, upper: bool = False) -> str | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text.upper() if upper else text


def _target_preset_defaults(rt: Runtime, target_name: str) -> dict[str, Any]:
    """Read current process/filament preset values (with ``inherits`` resolved) for form placeholders."""
    configured = rt.loaded.config.targets.get(target_name)
    if configured is None:
        return {}
    try:
        _, process, filaments = resolve_profiles(configured)
        proc = load_preset(process) if process.suffix.lower() == ".json" else {}
        fil = load_preset(filaments[0]) if filaments and filaments[0].suffix.lower() == ".json" else {}
    except (Print3DError, OSError, ValueError):
        return {}
    over = configured.overrides or {}

    def merged(key: str, source: dict[str, Any]) -> Any:
        return over[key] if key in over else source.get(key)

    defaults: dict[str, Any] = {
        "material": _opt_str(fil.get("filament_type"), upper=True),
        "layer_height": _opt_num(merged("layer_height", proc)),
        "infill_density": _opt_num(merged("sparse_infill_density", proc)),
        "infill": _opt_str(merged("sparse_infill_pattern", proc)),
        "walls": _opt_num(merged("wall_loops", proc)),
        "top_shells": _opt_num(merged("top_shell_layers", proc)),
        "bottom_shells": _opt_num(merged("bottom_shell_layers", proc)),
        "nozzle_temp": _opt_num(over.get("nozzle_temperature", fil.get("nozzle_temperature"))),
        # 2027-01-02 user directive: an untouched bed temperature slices at 65 °C
        # on every target, so the placeholder must not advertise a preset bed.
        "bed_temp": 65,
    }
    return {key: value for key, value in defaults.items() if value is not None}


def _query_first(query: str, key: str) -> str:
    values = parse_qs(query, keep_blank_values=True).get(key)
    return values[0].strip() if values else ""


def _query_type(query: str) -> str:
    return _query_first(query, "type") or "model"


def _search_args(query: str) -> dict[str, Any]:
    """Map ``/api/search`` params onto :meth:`CatalogService.search` (one parse)."""
    params = parse_qs(query, keep_blank_values=True)

    def first(key: str, default: str = "") -> str:
        values = params.get(key)
        return values[0].strip() if values else default

    tags = [part.strip() for raw in params.get("tags", []) for part in raw.split(",") if part.strip()]
    limit_raw = first("limit") or "20"
    try:
        limit = int(limit_raw)
    except ValueError:
        raise InvalidArgument(f"limit must be an integer (got {limit_raw!r})", hint="Example: /api/search?limit=20") from None
    args: dict[str, Any] = {
        "query": first("q"), "tags": tags or None, "status": first("status") or None,
        "type_": first("type") or "model", "sort": first("sort") or "updated_desc", "limit": limit,
    }
    if first("cursor"):
        args["cursor"] = first("cursor")
    return args


__all__ = ["DEFAULT_PORT", "Dashboard", "serve"]
