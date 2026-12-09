from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from .errors import AdapterUnavailable, InvalidArgument
from .printer_state import DEFAULT_TIMEOUT_S, PrinterState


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

    # -- plumbing ---------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        return headers

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_s,
            transport=self._transport,
            headers=self._headers(),
            follow_redirects=False,
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            with self._client() as client:
                response = client.request(method, path, **kwargs)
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
                hint="Set the api key (printer api_key_env or secrets.json providers.<id>).",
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

    # -- interface --------------------------------------------------------
    def status(self) -> PrinterState:  # pragma: no cover - overridden
        raise NotImplementedError

    def upload(self, path: Path, *, name: str) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    def start(self, filename: str) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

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
                    "to your firmware's calibration macro, then call printer(action='save')."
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

    def cancel(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError
