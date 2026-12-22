from __future__ import annotations

from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .errors import AdapterUnavailable, InvalidArgument
from .printer_state import DEFAULT_TIMEOUT_S


def _origin(url: str) -> tuple[str, str, int] | None:
    """Return the normalised (scheme, host, port) of an HTTP(S) URL, or None."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def same_origin(base_url: str, url: str) -> bool:
    """Whether *url* (relative or absolute) stays on *base_url*'s origin.

    Scheme, host and port must match exactly.  Used before every printer HTTP
    request so a configured URL (e.g. ``flow_calibration.factors_url``) can
    never forward credentials to another host; redirects are disabled anyway.
    """
    base = _origin(base_url)
    if base is None or not url or any(ch in url for ch in "\\\r\n\t"):
        return False
    try:
        resolved = urljoin(base_url.rstrip("/") + "/", url.strip())
    except ValueError:
        return False
    return _origin(resolved) == base


def _octoprint_state(
    printer: dict[str, Any],
    job: dict[str, Any],
    *,
    ready: str,
    legacy: bool = False,
) -> dict[str, Any]:
    """Map the OctoPrint ``/api/printer`` + ``/api/job`` payloads to state fields.

    OctoPrint calls a ready printer ``operational``; the legacy PrusaLink
    firmware shim calls it ``idle`` and keeps the raw ``text`` as ``detail``.
    """

    state_payload = printer.get("state") or {}
    flags = state_payload.get("flags") or {}
    text = state_payload.get("text")
    if flags.get("printing"):
        state = "printing"
    elif flags.get("paused"):
        state = "paused"
    elif flags.get("error") or flags.get("closedOrError"):
        state = "error"
    elif flags.get("operational"):
        state = ready
    elif legacy:
        state = str(text or "unknown").lower()
    else:
        state = str(text or "").lower() or "unknown"
    completion = (job.get("progress") or {}).get("completion")
    temps = printer.get("temperature") or {}
    file_payload = (job.get("job") or {}).get("file") or {}
    return {
        "online": True,
        "state": state,
        "detail": text if legacy else str(text or "") or None,
        "filename": file_payload.get("name") if legacy else file_payload.get("name") or None,
        "progress": float(completion) / 100.0 if isinstance(completion, (int, float)) else None,
        "bed_temp": (temps.get("bed") or {}).get("actual"),
        "nozzle_temp": (temps.get("tool0") or {}).get("actual"),
        "raw": (
            {"printer": printer, "job": job, "legacy": True}
            if legacy
            else {"flags": flags, "job": job.get("job") or {}}
        ),
    }


class _HttpPrinter:
    adapter = "http"

    def __init__(
        self,
        printer_id: str,
        *,
        base_url: str,
        api_key: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
        flow_calibration: dict[str, Any] | None = None,
        plate_keys: list[str] | None = None,
    ) -> None:
        if not base_url:
            raise InvalidArgument(f"Printer {printer_id} has no base_url")
        self.id = printer_id
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s
        self._transport = transport
        self.flow_calibration_cfg = dict(flow_calibration or {})
        self.plate_keys = list(plate_keys or [])
        # One client per adapter instance: it lives as long as the tool call
        # that built the adapter, and close() (or the context manager) ends it.
        self._client_instance: httpx.Client | None = None

    # -- plumbing ---------------------------------------------------------
    def _client_auth(self) -> httpx.Auth | None:
        """HTTP authentication applied to every request (Basic/Digest)."""

        return None

    def _new_client(self) -> httpx.Client:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_s,
            transport=self._transport,
            headers=headers,
            auth=self._client_auth(),
            follow_redirects=False,
        )

    def _client(self) -> httpx.Client:
        """Return the adapter's client, creating it on first use.

        Multi-request operations (OctoPrint status reads ``/api/printer`` and
        ``/api/job``, a send does status/upload/start) share one client and its
        connection pool; :meth:`close` releases it.
        """
        if self._client_instance is None:
            self._client_instance = self._new_client()
        return self._client_instance

    def close(self) -> None:
        """Close the pooled client. Idempotent, and a no-op when never used."""
        client, self._client_instance = self._client_instance, None
        if client is not None:
            client.close()

    def __enter__(self) -> _HttpPrinter:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not same_origin(self.base_url, path):
            raise InvalidArgument(
                f"{self.id}: refusing to send a request outside the configured printer origin",
                hint=(
                    "Use a path on the printer's configured base_url (scheme, host "
                    "and port must match)."
                ),
            )
        try:
            response = self._client().request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise AdapterUnavailable(
                f"{self.id}: {self.adapter} timed out after {self.timeout_s:g}s",
                hint="Check the printer address and network, or raise timeout_s.",
            ) from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(
                f"{self.id}: {self.adapter} is not reachable at {self.base_url}",
                details={"error": str(exc)},
                hint="Check base_url, that the printer is on, and its API is enabled.",
            ) from exc
        if 300 <= response.status_code < 400:
            raise AdapterUnavailable(
                f"{self.id}: {self.adapter} returned a redirect; refusing to follow it",
                details={
                    "status": response.status_code,
                    "location": response.headers.get("location", ""),
                },
                hint=(
                    "Point base_url directly at the printer. Following a redirect "
                    "would forward the API key or Authorization header to another origin."
                ),
            )
        if response.status_code in (401, 403):
            raise AdapterUnavailable(
                f"{self.id}: {self.adapter} rejected the API key",
                hint=(
                    "Set this printer's credential in the printer-only namespace: "
                    "PRINT3D_PRINTER_<ID>_<ROLE> env var or secrets.json "
                    "printers.<id>.<role> (api_key/access_code/password)."
                ),
            )
        if response.status_code >= 400:
            raise AdapterUnavailable(
                f"{self.id}: {self.adapter} returned HTTP {response.status_code}",
                details={"body": response.text[:500]},
            )
        return response

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _upload_multipart(
        self, url: str, name: str, data: bytes, *, form: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """POST one file as multipart/form-data and decode the JSON reply."""
        files = {"file": (name, data, "application/octet-stream")}
        return self._json(self._request("POST", url, files=files, data=form))

    # -- calibration ------------------------------------------------------
    def run_gcode(self, script: str) -> None:
        raise AdapterUnavailable(
            f"The {self.adapter!r} adapter cannot send raw G-code",
            hint="Configure a printer adapter that supports gcode/script, or calibrate in the slicer.",
        )

    def flow_calibration(self) -> dict[str, Any]:
        """Read vendor flow/pressure-advance factors from a configured JSON file."""
        url = str(self.flow_calibration_cfg.get("factors_url") or "").strip()
        if not url:
            return {"source": None, "factors": {}, "env": {}}
        if not same_origin(self.base_url, url):
            raise InvalidArgument(
                f"{self.id}: flow_calibration.factors_url must be same-origin with base_url",
                hint="Use a path on the printer's configured base_url.",
            )
        payload = self._json(self._request("GET", url))
        env = payload.get("env") if isinstance(payload, dict) else {}
        return {"source": url, "factors": self._flow_factors(payload), "env": env or {}}

    def _flow_factors(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(self.flow_calibration_cfg.get("factors_key") or "factor")
        node: Any = payload
        for part in key.split("."):
            if not isinstance(node, dict):
                node = {}
                break
            node = node.get(part)
        if not isinstance(node, dict):
            return {}
        keys = self.flow_calibration_cfg.get("extruder_keys") or []
        if keys:
            factors = {}
            for index, name in enumerate(keys):
                value = node.get(name)
                if isinstance(value, (int, float)):
                    factors[f"T{index}"] = float(value)
            return factors
        return {
            str(name): float(value)
            for name, value in node.items()
            if isinstance(value, (int, float))
        }

    def set_flow_calibrate(self, enabled: bool) -> None:
        """Run the configured calibration-enable/disable G-code before a print."""
        key = "enable_gcode" if enabled else "disable_gcode"
        script = str(self.flow_calibration_cfg.get(key) or "").strip()
        if not script:
            raise AdapterUnavailable(
                f"Printer {self.id} has no flow-calibration command configured",
                hint=(
                    "Set printers[].flow_calibration.enable_gcode (and disable_gcode) "
                    "to your firmware's calibration macro in config.json as the operator "
                    "(tool calls cannot set G-code), then retry."
                ),
            )
        self.run_gcode(script)

    def filament_slots(self) -> dict[str, Any]:
        """Report the filament loaded in each slot, when the printer publishes it.

        Adapters that cannot ask the firmware raise ``AdapterUnavailable`` so the
        caller keeps the configured table instead of clearing it.
        """
        raise AdapterUnavailable(
            f"The {self.adapter!r} adapter cannot report loaded filament",
            hint=(
                "Keep printers[].slots configured by hand with printer(action='save'); "
                "Moonraker/Klipper printers can report it."
            ),
        )
