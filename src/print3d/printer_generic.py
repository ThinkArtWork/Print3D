from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .errors import InvalidArgument
from .printer_http import _HttpPrinter
from .printer_state import DEFAULT_TIMEOUT_S, PrinterState


def _render_template(template: str, values: dict[str, str], *, label: str) -> str:
    """Fill ``{name}`` placeholders, refusing unknown keys instead of crashing."""

    try:
        rendered = template.format(**values)
    except KeyError as exc:
        raise InvalidArgument(
            f"{label} references an unknown placeholder: {exc.args[0]}",
            hint=f"Available placeholders: {', '.join(sorted(values))}",
        ) from exc
    except (IndexError, ValueError) as exc:
        raise InvalidArgument(f"{label} is not a valid template: {template!r}") from exc
    if not rendered.startswith("/"):
        raise InvalidArgument(
            f"{label} must be an absolute path on the printer, got {rendered!r}",
            hint='Start endpoint paths with "/" (for example "/api/status").',
        )
    return rendered


def _dig(payload: Any, path: str | None, default: Any = None) -> Any:
    if not path:
        return default
    value: Any = payload
    for part in str(path).split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit():
            index = int(part)
            value = value[index] if 0 <= index < len(value) else None
        else:
            return default
        if value is None:
            return default
    return value


_HTTP_SECTIONS = {
    "status": ("path",),
    "upload": ("path",),
    "start": ("path",),
    "cancel": ("path",),
}


def validate_http_config(config: dict[str, Any]) -> dict[str, Any]:
    """Validate the declarative adapter block, returning it for chaining."""

    if not isinstance(config, dict) or not config:
        raise InvalidArgument(
            "The http adapter needs an 'http' block",
            hint=(
                'Example: {"status": {"path": "/api/status", "map": {"state": "state"}}, '
                '"upload": {"path": "/api/files/{filename}"}, '
                '"start": {"path": "/api/files/{filename}/start"}, '
                '"cancel": {"path": "/api/job/cancel"}}'
            ),
        )
    for section, required in _HTTP_SECTIONS.items():
        value = config.get(section)
        if not isinstance(value, dict):
            raise InvalidArgument(
                f"The http adapter is missing the {section!r} section",
                hint=f'Add "http"."{section}" with a path.',
            )
        for key in required:
            if not isinstance(value.get(key), str) or not value[key].strip():
                raise InvalidArgument(
                    f"The http adapter's {section!r} section needs a {key!r} string"
                )
        method = value.get("method")
        if method is not None and not isinstance(method, str):
            raise InvalidArgument(f"The http adapter's {section!r} method must be a string")
    status_map = config["status"].get("map")
    if not isinstance(status_map, dict) or not isinstance(status_map.get("state"), str):
        raise InvalidArgument(
            'The http adapter\'s "status" section needs a "map" with a "state" field path',
            hint='Example: "map": {"state": "state", "progress": "progress"}',
        )
    return config


class HttpPrinter(_HttpPrinter):
    """Declarative adapter driven by the printer's ``http`` config block."""

    adapter = "http"

    def __init__(
        self,
        printer_id: str,
        *,
        base_url: str,
        http: dict[str, Any],
        api_key: str | None = None,
        username: str | None = None,
        password: str | None = None,
        storage: str = "local",
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            printer_id,
            base_url=base_url,
            api_key=api_key,
            timeout_s=timeout_s,
            transport=transport,
        )
        self.http = validate_http_config(http)
        self.username = username
        self.password = password
        self.storage = storage or "local"
        auth = self.http.get("auth") or {}
        kind = str(auth.get("type") or "none").lower()
        if kind not in {"none", "header", "basic", "digest"}:
            raise InvalidArgument(
                f"Unknown http auth type: {auth.get('type')}",
                hint="Use one of: none, header, basic, digest.",
            )
        self._auth_kind = kind

    def _client(self) -> httpx.Client:
        auth: httpx.Auth | None = None
        if self._auth_kind == "basic":
            auth = httpx.BasicAuth(self.username or "", self.password or "")
        elif self._auth_kind == "digest":
            auth = httpx.DigestAuth(self.username or "", self.password or "")
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_s,
            transport=self._transport,
            headers=self._headers(),
            auth=auth,
            follow_redirects=False,
        )

    def _values(self, **extra: str) -> dict[str, str]:
        values = {
            "base_url": self.base_url,
            "printer_id": self.id,
            "api_key": self.api_key or "",
            "username": self.username or "",
            "storage": self.storage,
        }
        values.update(extra)
        return values

    def _section(self, name: str) -> dict[str, Any]:
        return self.http[name]

    def _call(self, name: str, *, filename: str | None = None) -> httpx.Response:
        section = self._section(name)
        values = self._values(
            filename=quote(filename or "", safe=""),
            name=filename or "",
        )
        path = _render_template(str(section["path"]), values, label=f"http.{name}.path")
        method = str(section.get("method") or ("GET" if name == "status" else "POST")).upper()
        headers = {
            str(key): _render_template(str(value), values, label=f"http.{name}.headers")
            if isinstance(value, str) and value.startswith("/")
            else str(value)
            for key, value in (section.get("headers") or {}).items()
        }
        kwargs: dict[str, Any] = {"headers": headers} if headers else {}
        body = section.get("body")
        if isinstance(body, dict):
            kwargs["json"] = body
        return self._request(method, path, **kwargs)

    def status(self) -> PrinterState:
        section = self._section("status")
        values = self._values()
        path = _render_template(str(section["path"]), values, label="http.status.path")
        method = str(section.get("method") or "GET").upper()
        payload = self._json(self._request(method, path))
        mapping = section.get("map") or {}
        states = {str(k).upper(): str(v) for k, v in (section.get("states") or {}).items()}
        raw_state = str(_dig(payload, mapping.get("state"), "unknown"))
        state = states.get(raw_state.upper(), raw_state.lower())
        progress = _dig(payload, mapping.get("progress"))
        if isinstance(progress, (int, float)):
            if section.get("progress_percent", True) or progress > 1:
                progress = float(progress) / 100.0
            else:
                progress = float(progress)
        else:
            progress = None
        return PrinterState(
            online=True,
            state=state,
            detail=raw_state,
            filename=_dig(payload, mapping.get("filename")),
            progress=progress,
            bed_temp=_dig(payload, mapping.get("bed_temp")),
            nozzle_temp=_dig(payload, mapping.get("nozzle_temp")),
            raw={},
        )

    def upload(self, path: Path, *, name: str) -> str:
        section = self._section("upload")
        values = self._values(filename=quote(name, safe=""), name=name)
        target = _render_template(str(section["path"]), values, label="http.upload.path")
        method = str(section.get("method") or "PUT").upper()
        data = path.read_bytes()
        headers: dict[str, str] = {}
        if section.get("multipart"):
            field_name = str(section.get("field") or "file")
            content_type = str(section.get("content_type") or "application/octet-stream")
            self._request(method, target, files={field_name: (name, data, content_type)})
        else:
            headers["Content-Type"] = str(section.get("content_type") or "application/octet-stream")
            for key, value in (section.get("headers") or {}).items():
                headers[str(key)] = str(value).format(
                    **values,
                )
            self._request(method, target, content=data, headers=headers)
        return name

    def start(self, filename: str) -> None:
        self._call("start", filename=filename)

    def cancel(self) -> None:
        self._call("cancel")
