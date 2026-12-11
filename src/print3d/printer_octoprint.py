from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from .printer_http import _HttpPrinter, _octoprint_state
from .printer_state import PrinterState


class OctoPrintPrinter(_HttpPrinter):
    """OctoPrint's documented REST API (X-Api-Key)."""

    adapter = "octoprint"

    def run_gcode(self, script: str) -> None:
        self._request("POST", "/api/printer/command", json={"commands": [script]})

    def status(self) -> PrinterState:
        printer = self._json(self._request("GET", "/api/printer"))
        job_payload = self._json(self._request("GET", "/api/job"))
        return PrinterState(**_octoprint_state(printer, job_payload, ready="operational"))

    def upload(self, path: Path, *, name: str) -> str:
        payload = self._upload_multipart("/api/files/local", name, path.read_bytes())
        file_payload = (payload.get("files") or {}).get("local") or {}
        return str(file_payload.get("path") or file_payload.get("name") or name)

    def start(self, filename: str) -> None:
        self._request(
            "POST",
            f"/api/files/local/{quote(filename)}",
            json={"command": "select", "print": True},
        )

    def cancel(self) -> None:
        self._request("POST", "/api/job", json={"command": "cancel"})
