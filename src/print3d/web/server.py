"""Read-only web dashboard for the asset hub — ``print3d asset serve``.

Design authority: ``.print3d/analysis/asset-hub-dashboard-spec.md`` (dark theme
only, tags-only controlled vocabulary).  Hard red lines implemented here:

* **Loopback only.**  The server binds ``127.0.0.1`` and nothing else.  The
  ``host`` keyword exists for API compatibility with :func:`serve` callers but
  is validated; anything other than ``127.0.0.1`` raises.  The CLI never
  exposes a ``--host`` flag.
* **Read only.**  Only GET/HEAD are served; every other method gets 405.
  Mutations happen through the MCP tools' confirm flow, never over HTTP.
* **Catalog-only data.**  Every response is built from :class:`CatalogService`
  (the SQLite index).  The web layer never scans the workspace and never
  triggers a render: thumbnails are served from the preview cache when a PNG
  already exists, otherwise the UI falls back to a placeholder glyph.
"""

from __future__ import annotations

import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..assets import AssetStore, validate_asset_id
from ..catalog_service import CatalogService
from ..errors import InvalidArgument, NotFound, Print3DError
from ..viewer import viewer_alias_path
from ..workspace import Workspace

# The spec fixes the design tokens and layout but not a port; 8765 is picked
# to stay clear of the usual dev ports (8000/8080/3000/5000/9000).
DEFAULT_PORT = 8765

_LOOPBACK = "127.0.0.1"
_JSON_TYPE = "application/json; charset=utf-8"
_HTML_TYPE = "text/html; charset=utf-8"
_PNG_TYPE = "image/png"

# First-paint payload embedded into the page so the grid renders without a
# round trip; the token is replaced with JSON at request time.
_INITIAL_TOKEN = "__PRINT3D_INITIAL__"
_INITIAL_LIMIT = 60

_TEMPLATE = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
if _INITIAL_TOKEN not in _TEMPLATE:  # pragma: no cover - packaging guard
    raise RuntimeError(f"dashboard.html is missing the {_INITIAL_TOKEN} token")


def _fail_envelope(message: str, *, code: str, hint: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "hint": hint}}


class Dashboard:
    """Workspace + :class:`CatalogService` + the read-only HTTP server.

    :func:`serve` returns a started instance; :meth:`shutdown` stops it and
    closes the catalog.  The class doubles as a context manager::

        with serve(workspace) as dash:
            print(dash.port)
    """

    def __init__(
        self, workspace: Workspace | str | Path, *, catalog: Any | None = None
    ) -> None:
        self.workspace = workspace if isinstance(workspace, Workspace) else Workspace(workspace)
        self.service = (
            CatalogService(self.workspace)
            if catalog is None
            else CatalogService(self.workspace, catalog=catalog)
        )
        self.service.reindex()  # idempotent; keeps the index honest on startup
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------
    def start(self, *, port: int = DEFAULT_PORT, host: str = _LOOPBACK) -> Dashboard:
        """Bind the loopback HTTP server and start serving in a daemon thread."""
        if host != _LOOPBACK:
            raise InvalidArgument(
                f"The dashboard binds to {_LOOPBACK} only (got {host!r})",
                hint="Loopback-only is a deliberate red line; remote exposure is not supported.",
            )
        if self._server is not None:
            raise InvalidArgument(
                "Dashboard is already started", hint="Call shutdown() before starting again."
            )
        self._server = ThreadingHTTPServer((host, port), _make_handler(self))
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="print3d-dashboard", daemon=True
        )
        self._thread.start()
        return self

    def wait(self) -> None:
        """Block the calling thread until :meth:`shutdown` stops the server."""
        if self._thread is not None:
            self._thread.join()

    def shutdown(self) -> None:
        """Stop the server thread and close the catalog (safe to call twice)."""
        server, thread = self._server, self._thread
        self._server = self._thread = None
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

    # -- introspection -------------------------------------------------------
    @property
    def server_address(self) -> tuple[str, int] | None:
        """``(host, port)`` of the bound socket, or None before :meth:`start`."""
        return self._server.server_address if self._server is not None else None

    @property
    def port(self) -> int:
        if self._server is None:
            raise InvalidArgument(
                "Dashboard is not started", hint="Use serve() or Dashboard.start() first."
            )
        return int(self._server.server_address[1])


def serve(
    workspace: Workspace | str | Path,
    *,
    port: int = DEFAULT_PORT,
    host: str = _LOOPBACK,
) -> Dashboard:
    """Index ``workspace`` and start the read-only dashboard; returns a handle.

    ``host`` must stay ``127.0.0.1`` — see the module docstring.
    """
    dashboard = Dashboard(workspace)
    try:
        dashboard.start(port=port, host=host)
    except Exception:
        dashboard.shutdown()  # never leak the catalog on a failed start
        raise
    return dashboard


# --------------------------------------------------------------------------- #
# HTTP layer
# --------------------------------------------------------------------------- #


def _make_handler(dashboard: Dashboard) -> type[BaseHTTPRequestHandler]:
    """Bind a dashboard to a fresh handler subclass (one per server instance)."""

    class _Bound(_DashboardHandler):
        pass

    _Bound.dashboard = dashboard  # type: ignore[attr-defined]
    return _Bound


class _DashboardHandler(BaseHTTPRequestHandler):
    dashboard: Dashboard  # injected by _make_handler
    server_version = "Print3D-Dashboard"
    protocol_version = "HTTP/1.1"  # keep-alive; every response sets Content-Length

    # -- verbs ---------------------------------------------------------------
    def do_GET(self) -> None:
        self._dispatch(head_only=False)

    def do_HEAD(self) -> None:
        self._dispatch(head_only=True)

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    # -- routing ---------------------------------------------------------------
    def _dispatch(self, *, head_only: bool) -> None:
        url = urlparse(self.path)
        path, query = url.path, url.query
        try:
            if path == "/":
                self._respond(200, _HTML_TYPE, self._render_index(), head_only=head_only)
            elif path == "/api/search":
                payload = self.dashboard.service.search(**_search_args(query))
                self._respond(200, _JSON_TYPE, _json_bytes(payload), head_only=head_only)
            elif path == "/api/facets":
                payload = self.dashboard.service.facets(type_=_query_type(query))
                self._respond(200, _JSON_TYPE, _json_bytes(payload), head_only=head_only)
            elif path == "/api/detail":
                entity_id = _query_first(query, "id")
                if not entity_id:
                    raise InvalidArgument(
                        "Missing required parameter: id", hint="Example: /api/detail?id=a_..."
                    )
                payload = self.dashboard.service.detail(entity_id)
                self._respond(200, _JSON_TYPE, _json_bytes(payload), head_only=head_only)
            elif path.startswith("/thumb/"):
                self._send_thumbnail(path.removeprefix("/thumb/"), head_only)
            elif path.startswith("/viewer/"):
                self._send_viewer(path.removeprefix("/viewer/"), head_only)
            else:
                raise NotFound(
                    f"No such route: {path}",
                    hint="The dashboard serves /, /api/search, /api/facets, /api/detail, "
                    "/thumb/<asset_id>, /viewer/<asset_id>.",
                )
        except Print3DError as exc:
            if isinstance(exc, NotFound):
                status = 404
            elif isinstance(exc, InvalidArgument):
                status = 400
            else:
                status = 500
            self._respond(
                status, _JSON_TYPE, _json_bytes({"ok": False, "error": exc.to_dict()}),
                head_only=head_only,
            )
        except BrokenPipeError:
            pass  # client hung up; nothing to report
        except Exception:
            traceback.print_exc()
            self._respond(
                500,
                _JSON_TYPE,
                _json_bytes(
                    _fail_envelope(
                        "internal error",
                        code="internal_error",
                        hint="See the dashboard console for the traceback.",
                    )
                ),
                head_only=head_only,
            )

    def _method_not_allowed(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 0:
            self.rfile.read(min(length, 64 * 1024))  # drain so keep-alive stays sane
        self._respond(
            405,
            _JSON_TYPE,
            _json_bytes(
                _fail_envelope(
                    f"{self.command} is not allowed",
                    code="method_not_allowed",
                    hint="The dashboard is read-only; writes go through MCP confirm.",
                )
            ),
            extra_headers={"Allow": "GET, HEAD"},
        )

    # -- routes ------------------------------------------------------------------
    def _render_index(self) -> bytes:
        service = self.dashboard.service
        initial = {
            "search": service.search(limit=_INITIAL_LIMIT),
            "facets": service.facets(),
        }
        payload = json.dumps(initial, ensure_ascii=False).replace("</", "<\\/")
        return _TEMPLATE.replace(_INITIAL_TOKEN, payload).encode("utf-8")

    def _send_thumbnail(self, asset_id: str, head_only: bool) -> None:
        validate_asset_id(asset_id)  # rejects anything that is not a real id (400)
        png = self._cached_thumb(asset_id)
        if png is None:
            raise NotFound(
                f"No cached preview for {asset_id}",
                hint="Run `print3d preview <asset_id>` (or the MCP preview tool) first.",
            )
        self._respond(200, _PNG_TYPE, png.read_bytes(), head_only=head_only)

    def _cached_thumb(self, asset_id: str) -> Path | None:
        """Latest-revision preview PNG from ``cache/previews`` — never renders."""
        detail = self.dashboard.service.detail(asset_id)
        revisions = (detail["entity"].get("meta") or {}).get("revisions") or []
        if not revisions:
            return None
        revision = revisions[-1].get("revision")
        if not revision:
            return None
        candidate = (
            self.dashboard.workspace.root / "cache" / "previews" / f"{asset_id}_{revision}.png"
        )
        return candidate if candidate.is_file() else None

    def _send_viewer(self, asset_id: str, head_only: bool) -> None:
        validate_asset_id(asset_id)
        page = self._viewer_bytes(asset_id)
        if page is None:
            raise NotFound(
                f"No viewer generated for {asset_id}",
                hint="Run `print3d view <asset_id>` (or the MCP viewer tool) first.",
            )
        self._respond(200, _HTML_TYPE, page, head_only=head_only)

    def _viewer_bytes(self, asset_id: str) -> bytes | None:
        """Serve an existing viewer document via viewer.py's alias resolution."""
        detail = self.dashboard.service.detail(asset_id)
        entity = detail["entity"]
        store = AssetStore(self.dashboard.workspace)
        directory = store.asset_dir(asset_id)
        if not directory.is_dir():
            return None
        # Prefer the human-named alias when it exists, else the canonical file.
        path = viewer_alias_path(
            directory, name=str(entity.get("name") or ""), asset_id=asset_id
        )
        return path.read_bytes() if path.is_file() else None

    # -- helpers -------------------------------------------------------------------
    def _respond(
        self,
        status: int,
        content_type: str,
        body: bytes,
        *,
        head_only: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")  # data changes on reindex
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _query_first(query: str, key: str) -> str:
    values = parse_qs(query, keep_blank_values=True).get(key)
    return values[0].strip() if values else ""


def _query_type(query: str) -> str:
    return _query_first(query, "type") or "model"


def _search_args(query: str) -> dict[str, Any]:
    """Map ``/api/search`` query params onto :meth:`CatalogService.search`."""
    params = parse_qs(query, keep_blank_values=True)
    tags: list[str] = []
    for raw in params.get("tags", []):
        tags.extend(part.strip() for part in raw.split(",") if part.strip())
    limit_raw = _query_first(query, "limit") or "20"
    try:
        limit = int(limit_raw)
    except ValueError:
        raise InvalidArgument(
            f"limit must be an integer (got {limit_raw!r})",
            hint="Example: /api/search?limit=20",
        ) from None
    args: dict[str, Any] = {
        "query": _query_first(query, "q"),
        "tags": tags or None,
        "status": _query_first(query, "status") or None,
        "type_": _query_type(query),
        "sort": _query_first(query, "sort") or "updated_desc",
        "limit": limit,
    }
    cursor = _query_first(query, "cursor")
    if cursor:
        args["cursor"] = cursor
    return args


__all__ = ["DEFAULT_PORT", "Dashboard", "serve"]
