"""Client for the optional Blender GUI bridge (``blender_addon.py``).

Attach mode is optional: when no bridge is listening the caller gets a plain
"not available" answer and headless ``blender_run`` keeps working unchanged.
Exec calls require the per-session token the addon writes to
``~/.print3d/bridge-token`` (override with ``PRINT3D_BLENDER_TOKEN_FILE``).
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any

from .errors import AdapterUnavailable

ADDON_ID = "print3d-bridge"
DEFAULT_PORT = 9876
DEFAULT_TIMEOUT = 20.0
DEFAULT_TOKEN_FILE = Path.home() / ".print3d" / "bridge-token"


def addon_path() -> Path:
    """Absolute path of the addon users install inside Blender."""

    return Path(__file__).with_name("blender_addon.py")


def token_path() -> Path:
    """Where the addon stores its token; both sides read the same file."""

    return Path(os.environ.get("PRINT3D_BLENDER_TOKEN_FILE", DEFAULT_TOKEN_FILE))


def read_token() -> str | None:
    try:
        token = token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return token or None


def _unavailable(base: dict[str, Any], reason: str, error: str, hint: str | None) -> dict[str, Any]:
    """A probe answer for a bridge that cannot be used, keeping the paths."""

    return {**base, "available": False, "reason": reason, "error": error, "hint": hint}


def _request(payload: dict[str, Any], *, port: int, timeout: float) -> dict[str, Any]:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            line = sock.makefile("rb").readline(4_000_000)
    except OSError as exc:
        raise AdapterUnavailable(
            f"Blender bridge is not reachable on 127.0.0.1:{port} ({exc})",
            hint=(
                "Install and enable the Print3D addon in Blender (Install.. "
                f"from {addon_path()}), or keep using headless blender_scene(action='build')."
            ),
        ) from exc
    try:
        return json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AdapterUnavailable(
            "Blender bridge returned an unreadable reply",
            hint="Restart Blender, or disable and re-enable the Print3D Bridge addon.",
        ) from exc


def probe(*, port: int = DEFAULT_PORT, timeout: float = 1.5) -> dict[str, Any]:
    """Ping the GUI; never raises, so an absent bridge is a normal answer."""

    base = {
        "port": port,
        "addon_path": str(addon_path()),
        "token_path": str(token_path()),
    }
    try:
        reply = _request({"action": "ping"}, port=port, timeout=timeout)
    except AdapterUnavailable as exc:
        return _unavailable(base, "unreachable", exc.message, exc.hint)
    if reply.get("addon") != ADDON_ID:
        return _unavailable(
            base,
            "foreign_bridge",
            f"Port {port} is answered by another bridge, not the Print3D addon",
            (
                "Close that Blender bridge, or set PRINT3D_BLENDER_PORT / "
                "blender_scene(port=...) to a free port. Headless "
                "blender_scene(action='build') is unaffected."
            ),
        )
    return {
        **base,
        "available": True,
        "version": reply.get("version"),
        "file": reply.get("file"),
        "objects": reply.get("objects") or [],
        "authenticated": bool(read_token()),
    }


def execute(
    script: str,
    *,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    screenshot: str = "",
) -> dict[str, Any]:
    """Run one snippet in the live GUI and return its JSON reply."""

    token = read_token()
    if token is None:
        raise AdapterUnavailable(
            f"Blender bridge token not found at {token_path()}",
            hint=(
                "Enable the Print3D Bridge addon in Blender (it writes the token "
                "when enabled), or set PRINT3D_BLENDER_TOKEN_FILE to the file the "
                "addon used."
            ),
        )
    payload: dict[str, Any] = {
        "action": "exec",
        "addon": ADDON_ID,
        "token": token,
        "script": script,
        "timeout": timeout,
    }
    if screenshot:
        payload["screenshot"] = screenshot
    reply = _request(payload, port=port, timeout=timeout + 5)
    error = str(reply.get("error") or "")
    if reply.get("ok") is False and "token" in error:
        raise AdapterUnavailable(
            f"Blender bridge rejected the token ({error})",
            hint=(
                "Disable and re-enable the Print3D Bridge addon so it writes a "
                "fresh token, then retry."
            ),
        )
    return reply
