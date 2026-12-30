"""Read-only web dashboard for the asset hub — ``print3d asset serve``.

Binds ``127.0.0.1`` only, serves GET/HEAD only, reads the SQLite catalog only, and
serves cached preview PNGs / existing viewers without rendering or scanning assets.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..assets import AssetStore, validate_asset_id
from ..catalog import IMAGE_MIME
from ..catalog_service import CatalogService
from ..errors import InvalidArgument, NotFound, Print3DError
from ..viewer import viewer_alias_path
from ..workspace import Workspace

DEFAULT_PORT = 8765
_LOOPBACK = "127.0.0.1"
_JSON_TYPE = "application/json; charset=utf-8"
_HTML_TYPE = "text/html; charset=utf-8"
_PNG_TYPE = "image/png"
_INITIAL_TOKEN = "__PRINT3D_INITIAL__"
_INITIAL_LIMIT = 60
_REFERENCE_ID_RE = re.compile(r"^r_[A-Za-z0-9_]{6,64}$")
_REFERENCE_FIELDS = ("file", "prompt", "provider", "model", "size", "mime")
_SLICE_FIELDS = (
    "asset_id", "revision", "target", "printer_model", "ok", "duration_s", "error",
    "material", "layer_height", "infill_density", "gcode", "estimated_seconds", "total_layers",
)
_PRINT_FIELDS = (
    "printer_id", "slice_id", "asset_id", "revision", "started", "flow_calibrate",
    "filename", "error", "error_code", "duration_seconds", "finished_at",
)

_TEMPLATE = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
if _INITIAL_TOKEN not in _TEMPLATE:  # pragma: no cover - packaging guard
    raise RuntimeError(f"dashboard.html is missing the {_INITIAL_TOKEN} token")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # default 5 drops bursts when the page loads cards/thumbs


class Dashboard:
    """Workspace + CatalogService + loopback read-only HTTP server."""

    def __init__(self, workspace: Workspace | str | Path, *, catalog: Any | None = None) -> None:
        self.workspace = workspace if isinstance(workspace, Workspace) else Workspace(workspace)
        self.service = CatalogService(self.workspace, catalog=catalog) if catalog is not None else CatalogService(self.workspace)
        self._store = AssetStore(self.workspace)
        self.service.reindex()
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
        return self

    def wait(self) -> None:
        """Block the calling thread until :meth:`shutdown` stops the server."""
        if self._thread is not None:
            self._thread.join()

    def shutdown(self) -> None:
        """Stop the server thread and close the catalog (safe to call twice)."""
        server, thread, self._server, self._thread = self._server, self._thread, None, None
        if server is not None:
            server.shutdown()
            server.server_close()
            if thread is not None:
                thread.join(timeout=5)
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


def serve(workspace: Workspace | str | Path, *, port: int = DEFAULT_PORT, host: str = _LOOPBACK) -> Dashboard:
    """Index ``workspace`` and start the read-only dashboard; returns a handle."""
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
        too_large = False
        with contextlib.suppress(ValueError):
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(min(length, 64 * 1024))
                too_large = length > 64 * 1024
        if too_large:
            # Do not let the unread request body be parsed as the next request.
            self.close_connection = True
        self._respond(
            405, _JSON_TYPE,
            _json_bytes(_fail_envelope(
                f"{self.command} is not allowed", code="method_not_allowed",
                hint="The dashboard is read-only; writes go through MCP confirm.",
            )),
            extra_headers={"Allow": "GET, HEAD", **({"Connection": "close"} if too_large else {})},
        )

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _method_not_allowed

    def _dispatch(self, *, head_only: bool) -> None:
        if not _host_allowed(self.headers.get("Host")):
            self._respond(403, _JSON_TYPE, _json_bytes(_fail_envelope(
                "Host not allowed",
                code="forbidden_host",
                hint="Open the dashboard via http://127.0.0.1:<port>/ or http://localhost:<port>/.",
            )), head_only=head_only)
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
                self._respond(200, _JSON_TYPE, _json_bytes(_web_detail(self.dashboard.service, entity_id)), head_only=head_only)
            elif path.startswith("/thumb/"):
                self._send_thumbnail(path.removeprefix("/thumb/"), head_only)
            elif path.startswith("/viewer/"):
                self._send_viewer(path.removeprefix("/viewer/"), head_only)
            else:
                raise NotFound(
                    f"No such route: {path}",
                    hint="The dashboard serves /, /api/search, /api/facets, /api/detail, /thumb/<asset_id>, /viewer/<asset_id>.",
                )
        except Print3DError as exc:
            status = 404 if isinstance(exc, NotFound) else 400 if isinstance(exc, InvalidArgument) else 500
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self._respond(status, _JSON_TYPE, _json_bytes({"ok": False, "error": exc.to_dict()}), head_only=head_only)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self._respond(500, _JSON_TYPE, _json_bytes(_fail_envelope(
                    "internal error", code="internal_error", hint="See the dashboard console for the traceback."
                )), head_only=head_only)

    def _render_index(self) -> bytes:
        service = self.dashboard.service
        initial = {"search": service.search(limit=_INITIAL_LIMIT), "facets": service.facets()}
        # Escaping every "<" keeps "</script>" and "<!--<script>" inert in the inline JSON.
        payload = json.dumps(initial, ensure_ascii=False).replace("<", "\\u003c")
        return _TEMPLATE.replace(_INITIAL_TOKEN, payload).encode("utf-8")

    def _send_thumbnail(self, asset_id: str, head_only: bool) -> None:
        if asset_id.startswith("r_"):
            self._send_reference_image(asset_id, head_only)
            return
        validate_asset_id(asset_id)
        entity = self.dashboard.service.catalog.get(asset_id)
        revisions = ((entity or {}).get("meta") or {}).get("revisions") or []
        last = revisions[-1] if revisions and isinstance(revisions[-1], dict) else {}
        revision = str(last.get("revision") or "")
        if not re.fullmatch(r"v\d{3,}", revision):
            raise NotFound(f"No cached preview for {asset_id}", hint="Run preview first (CLI or model_preview).")
        candidate = self._cached_preview(asset_id, revision)
        if candidate is None:
            raise NotFound(f"No cached preview for {asset_id}", hint="Run preview first (CLI or model_preview).")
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

    def _cached_preview(self, asset_id: str, revision: str) -> Path | None:
        """Locate a cached PNG for the exact revision across preview writers; never render.

        Both ``asset_id`` and ``revision`` are strict-validated here (no glob/path metacharacters).
        Matches CLI default ``<id>_<rev>.png``, MCP raster ``<id>_<rev>_<digest>_WxH_<views>.png``
        and Blender subdirs ``<id>_<rev>_<digest>_render_<key>/render_<view>.png``; prefers ``iso``.
        """
        previews = self.dashboard.workspace.root / "cache" / "previews"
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
        for key, value in (extra_headers or {}).items():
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


def _web_detail(service: CatalogService, entity_id: str) -> dict[str, Any]:
    """Project entity detail to what the drawer renders, dropping path/build logs."""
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
        slim["meta"] = {"kind": meta.get("kind"), "revisions": revisions}
    else:
        fields = {"reference": _REFERENCE_FIELDS, "slice": _SLICE_FIELDS, "print": _PRINT_FIELDS}.get(entity_type, ())
        slim["meta"] = {key: meta.get(key) for key in ("kind", *fields) if key in meta}
        for key in ("bytes", "sha256"):
            if entity.get(key) is not None:
                slim[key] = entity[key]
    return {"entity": slim, "provenance": data["provenance"], "related": service.relations(entity_id)}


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
