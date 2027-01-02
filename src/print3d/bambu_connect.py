"""Bambu Connect handoff for firmware-gated Bambu LAN printers.

Recent Bambu firmware (A1 fw 01.09+, introduced with the 2025-01 firmware
authorization change) refuses third-party direct LAN ``project_file`` start
commands; Bambu Connect — Bambu's official forwarding app — is the sanctioned
channel.  Integration is an OS-level URL-scheme handoff, not a network API:

1. write the sliced ``gcode.3mf`` to disk (``bambu.build_3mf`` output);
2. open ``bambu-connect://import-file?path=<urlencoded abs path>&name=<encoded>&version=1.0.0``;
3. Bambu Connect (user logged in) imports the file; the user confirms inside
   the app and Connect transfers it to the printer.

The handoff is fire-and-forget: Print3D cannot observe the print from here,
so the send job reports ``transport="bambu_connect"`` and the dashboard labels
the record "handed off — awaiting the printer".  See
https://wiki.bambulab.com/zh/software/bambu-connect for the scheme contract.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from .errors import AdapterUnavailable

WIKI_URL = "https://wiki.bambulab.com/zh/software/bambu-connect"
_INSTALL_HINT = "Install Bambu Connect (beta), launch it once and log in, then send again."

__all__ = ["WIKI_URL", "is_installed", "import_url", "handoff"]


def _win_protocol_registered() -> bool:
    """True when the ``bambu-connect://`` URL protocol has a handler."""
    try:
        import winreg
    except ImportError:  # pragma: no cover - non-Windows
        return False
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"Software\Classes\bambu-connect\shell\open\command"):
                return True
        except OSError:
            continue
    return False


def _win_exe_path() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    candidate = Path(local) / "Programs" / "bambu-connect" / "Bambu Connect.exe"
    return candidate if candidate.is_file() else None


def is_installed() -> bool:
    """Best-effort detection: protocol handler or a known install location.

    The installer does not register the URL protocol until the app has been
    launched once, so the exe location counts as installed too; ``handoff``
    then fails with a clear "launch it once" hint if the protocol is missing.
    """
    if sys.platform == "win32":
        return _win_protocol_registered() or _win_exe_path() is not None
    if sys.platform == "darwin":
        return Path("/Applications/Bambu Connect.app").exists()
    return False  # the official wiki lists the Linux build as "in development"


def import_url(path: Path, name: str) -> str:
    """The documented ``bambu-connect://import-file`` URL for one gcode.3mf."""
    return (
        "bambu-connect://import-file"
        f"?path={quote(str(Path(path).resolve()), safe='')}"
        f"&name={quote(name, safe='')}"
        "&version=1.0.0"
    )


def handoff(path: Path, *, name: str) -> str:
    """Hand one gcode.3mf file to Bambu Connect; returns the URL opened.

    Raises ``AdapterUnavailable`` when the app is missing or the OS cannot
    open the scheme (e.g. the protocol is not registered yet because the app
    never ran).  Never talks to the printer itself.
    """
    path = Path(path)
    if not path.is_file():
        raise AdapterUnavailable(f"Handoff file is missing: {path}")
    if not is_installed():
        raise AdapterUnavailable(
            "Bambu Connect is not installed; Bambu printers receive prints through it",
            hint=f"{_INSTALL_HINT} Download: {WIKI_URL}",
        )
    url = import_url(path, name)
    try:
        if sys.platform == "win32":
            os.startfile(url)
        elif sys.platform == "darwin":
            subprocess.run(["open", url], check=True)
        else:  # pragma: no cover - the Linux build is still in development
            subprocess.run(["xdg-open", url], check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AdapterUnavailable(
            "Could not open Bambu Connect; launch it once, then send again",
            hint=f"{_INSTALL_HINT} ({exc})",
        ) from exc
    return url
