from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import httpx

from .errors import AdapterUnavailable
from .printer_http import _HttpPrinter
from .printer_state import DEFAULT_TIMEOUT_S, PrinterState

_PRUSALINK_STATES = {
    "IDLE": "idle",
    "READY": "idle",
    "PRINTING": "printing",
    "PAUSED": "paused",
    "FINISHED": "complete",
    "STOPPED": "cancelled",
    "CANCELLED": "cancelled",
    "ERROR": "error",
    "ATTENTION": "error",
    "BUSY": "busy",
    "PREPARING": "preparing",
}


class PrusaLinkPrinter(_HttpPrinter):
    """PrusaLink (local Prusa firmware API, HTTP Digest auth)."""

    adapter = "prusalink"

    def __init__(
        self,
        printer_id: str,
        *,
        base_url: str,
        username: str = "maker",
        password: str | None = None,
        storage: str = "local",
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            printer_id,
            base_url=base_url,
            api_key=None,
            timeout_s=timeout_s,
            transport=transport,
        )
        self.username = username or "maker"
        self.password = password or ""
        self.storage = storage or "local"
        if not self.password:
            raise AdapterUnavailable(
                f"Printer {printer_id} has no PrusaLink password",
                hint=(
                    f"Store the PrusaLink password in secrets.json under providers.{printer_id}, "
                    "or set password_env."
                ),
            )

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_s,
            transport=self._transport,
            headers={"Accept": "application/json"},
            auth=httpx.DigestAuth(self.username, self.password),
            follow_redirects=False,
        )

    def _file_path(self, filename: str) -> str:
        name = filename
        prefix = f"{self.storage}/"
        if name.startswith(prefix):
            name = name[len(prefix) :]
        return f"/api/v1/files/{self.storage}/{quote(name, safe='')}"

    def status(self) -> PrinterState:
        try:
            payload = self._json(self._request("GET", "/api/v1/status"))
        except AdapterUnavailable as first_error:
            try:
                return self._legacy_status()
            except AdapterUnavailable:
                raise first_error from None
        printer = payload.get("printer") or {}
        job = payload.get("job") or {}
        temps = printer.get("temperature") or {}
        raw_state = str(printer.get("state") or "unknown")
        state = _PRUSALINK_STATES.get(raw_state.upper(), raw_state.lower())
        progress = job.get("progress")
        if isinstance(progress, (int, float)):
            progress = float(progress) / 100.0 if progress > 1 else float(progress)
        else:
            progress = None
        file_payload = job.get("file") or {}
        bed = (temps.get("bed") or {}).get("actual")
        tool = (temps.get("tool0") or {}).get("actual")
        return PrinterState(
            online=True,
            state=state,
            detail=raw_state,
            filename=file_payload.get("name") or file_payload.get("display_name"),
            progress=progress,
            bed_temp=bed,
            nozzle_temp=tool,
            raw={"printer": printer, "job": job},
        )

    def _legacy_status(self) -> PrinterState:
        """Fallback for firmware that only ships the OctoPrint-compatible shim."""

        printer = self._json(self._request("GET", "/api/printer"))
        job = self._json(self._request("GET", "/api/job"))
        state_payload = printer.get("state") or {}
        flags = state_payload.get("flags") or {}
        if flags.get("printing"):
            state = "printing"
        elif flags.get("paused"):
            state = "paused"
        elif flags.get("error") or flags.get("closedOrError"):
            state = "error"
        elif flags.get("operational"):
            state = "idle"
        else:
            state = str(state_payload.get("text") or "unknown").lower()
        temps = printer.get("temperature") or {}
        progress = (job.get("progress") or {}).get("completion")
        file_payload = (job.get("job") or {}).get("file") or {}
        return PrinterState(
            online=True,
            state=state,
            detail=state_payload.get("text"),
            filename=file_payload.get("name"),
            progress=float(progress) / 100.0 if isinstance(progress, (int, float)) else None,
            bed_temp=(temps.get("bed") or {}).get("actual"),
            nozzle_temp=(temps.get("tool0") or {}).get("actual"),
            raw={"printer": printer, "job": job, "legacy": True},
        )

    def upload(self, path: Path, *, name: str) -> str:
        self._request(
            "PUT",
            self._file_path(name),
            content=path.read_bytes(),
            headers={
                "Content-Type": "application/octet-stream",
                "Print-After-Upload": "?0",
                "Overwrite": "?1",
            },
        )
        return f"{self.storage}/{name}"

    def start(self, filename: str) -> None:
        self._request("POST", self._file_path(filename))

    def cancel(self) -> None:
        self._request("DELETE", "/api/v1/job")
