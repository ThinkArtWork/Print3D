from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .errors import InvalidArgument
from .printer_http import _HttpPrinter
from .printer_state import DEFAULT_TIMEOUT_S, PrinterState

_HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


def _render_value(template: str, values: Mapping[str, str], *, label: str) -> str:
    """Fill ``{name}`` placeholders, refusing unknown keys instead of crashing."""

    try:
        return str(template).format(**values)
    except KeyError as exc:
        raise InvalidArgument(
            f"{label} references an unknown placeholder: {exc.args[0]}",
            hint=f"Available placeholders: {', '.join(sorted(values))}",
        ) from exc
    except (IndexError, ValueError) as exc:
        raise InvalidArgument(f"{label} is not a valid template: {template!r}") from exc


def _render_path(template: str, values: Mapping[str, str], *, label: str) -> str:
    """Render a printer endpoint and keep the path-absolute invariant."""

    rendered = _render_value(template, values, label=label)
    if not rendered.startswith("/"):
        raise InvalidArgument(
            f"{label} must be an absolute path on the printer, got {rendered!r}",
            hint='Start endpoint paths with "/" (for example "/api/status").',
        )
    return rendered


def _render_headers(
    headers: Any,
    values: Mapping[str, str],
    *,
    label: str,
) -> dict[str, str]:
    """Render every configured header, for every HTTP operation."""

    if headers is None:
        return {}
    if not isinstance(headers, dict):
        raise InvalidArgument(f"{label} must be an object")
    rendered: dict[str, str] = {}
    for key, value in headers.items():
        rendered[str(key)] = _render_value(str(value), values, label=label)
    return rendered


def _validate_auth(config: dict[str, Any]) -> dict[str, Any] | None:
    """Validate and return the optional auth block."""

    auth = config.get("auth")
    if auth is None:
        return None
    if not isinstance(auth, dict):
        raise InvalidArgument('The http adapter\'s "auth" must be an object')
    kind = str(auth.get("type") or "none").lower()
    if kind not in {"none", "header", "basic", "digest"}:
        raise InvalidArgument(
            f"Unknown http auth type: {auth.get('type')}",
            hint="Use one of: none, header, basic, digest.",
        )
    if kind == "none":
        return auth
    if kind != "header":
        return auth
    legacy_name = "name" not in auth
    name = auth.get("header") if legacy_name else auth.get("name")
    if not isinstance(name, str) or not name.strip():
        raise InvalidArgument(
            'http.auth type "header" needs a non-empty "name"',
            hint='Example: {"type": "header", "name": "Authorization", "value": "Bearer {api_key}"}',
        )
    name = name.strip()
    if not _HEADER_NAME.fullmatch(name):
        raise InvalidArgument(
            f"http.auth header name is not a valid HTTP token: {name!r}",
            hint="Use letters, digits and token characters such as '-' or '_'.",
        )
    if legacy_name:
        value = auth.get("value", "{api_key}")
    else:
        if "value" not in auth:
            raise InvalidArgument(
                'http.auth type "header" with "name" also needs a "value" template',
                hint='Example: "value": "Bearer {api_key}"',
            )
        value = auth["value"]
    if not isinstance(value, str):
        raise InvalidArgument('http.auth "value" must be a string')
    if "\r" in value or "\n" in value:
        raise InvalidArgument(
            "http.auth header value must not contain CR or LF",
            hint="Header values cannot contain newlines; configure one value only.",
        )
    return auth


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
    progress_scale = config["status"].get("progress_scale")
    if progress_scale is not None and str(progress_scale).lower() not in {
        "fraction",
        "percent",
    }:
        raise InvalidArgument(
            '"status.progress_scale" must be "fraction" or "percent"',
            hint=(
                "Use percent when the printer reports 0-100, fraction when it "
                "reports 0-1. The legacy progress_percent flag still works."
            ),
        )
    _validate_auth(config)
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
        self._auth_kind = kind
        self._auth_header: tuple[str, str] | None = None
        if kind == "header":
            # ``header`` is the legacy spelling for the header name.  ``value``
            # defaults to the API key so old configs keep working unchanged.
            name = str(auth.get("header") if "name" not in auth else auth["name"]).strip()
            value = auth.get("value", "{api_key}") if "name" not in auth else auth["value"]
            self._auth_header = (name, str(value))

    def _auth_headers(self) -> dict[str, str]:
        if self._auth_header is None:
            return {}
        name, template = self._auth_header
        value = _render_value(template, self._values(), label="http.auth.value")
        if "\r" in value or "\n" in value:
            raise InvalidArgument(
                "The rendered http.auth header value contains CR or LF",
                hint="Check the API key or the auth value template.",
            )
        return {name: value}

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        # Authentication is a transport concern: apply it to status, upload,
        # start and cancel alike, and let explicit auth win over section headers.
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.update(self._auth_headers())
        if headers:
            kwargs["headers"] = headers
        return super()._request(method, path, **kwargs)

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
        path = _render_path(str(section["path"]), values, label=f"http.{name}.path")
        method = str(section.get("method") or ("GET" if name == "status" else "POST")).upper()
        headers = _render_headers(
            section.get("headers"),
            values,
            label=f"http.{name}.headers",
        )
        kwargs: dict[str, Any] = {"headers": headers} if headers else {}
        body = section.get("body")
        if isinstance(body, dict):
            kwargs["json"] = body
        return self._request(method, path, **kwargs)

    def status(self) -> PrinterState:
        section = self._section("status")
        values = self._values()
        path = _render_path(str(section["path"]), values, label="http.status.path")
        method = str(section.get("method") or "GET").upper()
        headers = _render_headers(
            section.get("headers"),
            values,
            label="http.status.headers",
        )
        payload = self._json(
            self._request(method, path, **({"headers": headers} if headers else {}))
        )
        mapping = section.get("map") or {}
        states = {str(k).upper(): str(v) for k, v in (section.get("states") or {}).items()}
        raw_state = str(_dig(payload, mapping.get("state"), "unknown"))
        state = states.get(raw_state.upper(), raw_state.lower())
        progress = _dig(payload, mapping.get("progress"))
        if isinstance(progress, (int, float)):
            scale = str(
                section.get("progress_scale")
                or ("percent" if section.get("progress_percent", True) else "fraction")
            ).lower()
            progress = float(progress) / 100.0 if scale == "percent" else float(progress)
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
        target = _render_path(str(section["path"]), values, label="http.upload.path")
        method = str(section.get("method") or "PUT").upper()
        data = path.read_bytes()
        headers = _render_headers(
            section.get("headers"),
            values,
            label="http.upload.headers",
        )
        if section.get("multipart"):
            field_name = str(section.get("field") or "file")
            content_type = str(section.get("content_type") or "application/octet-stream")
            self._request(
                method,
                target,
                files={field_name: (name, data, content_type)},
                headers=headers or None,
            )
        else:
            headers.setdefault(
                "Content-Type",
                str(section.get("content_type") or "application/octet-stream"),
            )
            self._request(method, target, content=data, headers=headers)
        return name

    def start(self, filename: str) -> None:
        self._call("start", filename=filename)

    def cancel(self) -> None:
        self._call("cancel")
