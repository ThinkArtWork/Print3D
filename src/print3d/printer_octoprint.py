from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from .printer_http import _HttpPrinter
from .printer_state import PrinterState


class OctoPrintPrinter(_HttpPrinter):
    """OctoPrint's documented REST API (X-Api-Key)."""

    adapter = "octoprint"

    def run_gcode(self, script: str) -> None:
        self._request("POST", "/api/printer/command", json={"commands": [script]})

    def status(self) -> PrinterState:
        printer = self._json(self._request("GET", "/api/printer"))
        job_payload = self._json(self._request("GET", "/api/job"))
        state_payload = printer.get("state") or {}
        flags = state_payload.get("flags") or {}
        text = str(state_payload.get("text") or "")
        if flags.get("printing"):
            state = "printing"
        elif flags.get("paused"):
            state = "paused"
        elif flags.get("error") or flags.get("closedOrError"):
            state = "error"
        elif flags.get("operational"):
            state = "operational"
        else:
            state = text.lower() or "unknown"
        progress_payload = (job_payload.get("progress") or {}).get("completion")
        progress = (
            float(progress_payload) / 100.0 if isinstance(progress_payload, (int, float)) else None
        )
        file_payload = (job_payload.get("job") or {}).get("file") or {}
        temps = printer.get("temperature") or {}
        tool = temps.get("tool0") or {}
        bed = temps.get("bed") or {}
        return PrinterState(
            online=True,
            state=state,
            detail=text or None,
            filename=file_payload.get("name") or None,
            progress=progress,
            bed_temp=bed.get("actual"),
            nozzle_temp=tool.get("actual"),
            raw={"flags": flags, "job": job_payload.get("job") or {}},
        )

    def upload(self, path: Path, *, name: str) -> str:
        response = self._request(
            "POST",
            "/api/files/local",
            files={"file": (name, path.read_bytes(), "application/octet-stream")},
        )
        payload = self._json(response)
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
