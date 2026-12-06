"""Optional Blender GUI bridge (Print3D addon, not a Print3D module).

Install from Blender's Preferences > Add-ons > Install.. and enable
"Print3D Bridge".  It listens on 127.0.0.1:9876 (override with
PRINT3D_BLENDER_PORT) so a local agent can ask the live GUI for its version,
run a short bpy snippet, or capture a screenshot.

Security model:
- loopback only, one connection at a time, replies only to loopback peers;
- a random token is generated when the addon is enabled, stored at
  ``~/.print3d/bridge-token`` (override with PRINT3D_BLENDER_TOKEN_FILE) and
  required for action=exec;
- ping is unauthenticated but identifies the bridge (``addon`` field) so a
  different Blender bridge on the same port is never mistaken for this one;
- scripts are capped at 200 KB before compilation.
"""

import contextlib
import hmac
import json
import os
import queue
import secrets
import socket
import threading
import traceback
from pathlib import Path

import bpy

bl_info = {
    "name": "Print3D Bridge",
    "author": "ThinkArtWork",
    "version": (0, 2, 0),
    "blender": (4, 2, 0),
    "location": "Background (no panel)",
    "description": "Let a local Print3D agent inspect or drive this Blender session",
    "category": "Development",
}

ADDON_ID = "print3d-bridge"
DEFAULT_PORT = 9876
DEFAULT_TOKEN_FILE = Path.home() / ".print3d" / "bridge-token"
MAX_SCRIPT_BYTES = 200_000
TOKEN = ""


def _token_file() -> Path:
    return Path(os.environ.get("PRINT3D_BLENDER_TOKEN_FILE", DEFAULT_TOKEN_FILE))


def _write_token() -> str:
    """Create a fresh token with owner-only permissions and return it."""

    path = _token_file()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(path.parent, 0o700)
    token = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token)
    return token


def _remove_token() -> None:
    with contextlib.suppress(OSError):
        _token_file().unlink()


def _reply_objects() -> list[str]:
    return [obj.name for obj in bpy.data.objects]


def _authorised(request: dict) -> bool:
    supplied = request.get("token")
    return isinstance(supplied, str) and bool(TOKEN) and hmac.compare_digest(supplied, TOKEN)


def _execute(payload: dict) -> dict:
    code = payload.get("script")
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "error": "script is required for action=exec"}
    if len(code.encode("utf-8")) > MAX_SCRIPT_BYTES:
        return {"ok": False, "error": f"script exceeds {MAX_SCRIPT_BYTES} bytes"}
    namespace = {"bpy": bpy, "mathutils": __import__("mathutils")}
    try:
        exec(compile(code, "<print3d-attach>", "exec"), namespace)
    except Exception:
        return {"ok": False, "error": traceback.format_exc(limit=4)}
    reply = {"ok": True, "result": namespace.get("result"), "objects": _reply_objects()}
    reply["version"] = bpy.app.version_string
    return reply


def _screenshot(path: str) -> str | None:
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            bpy.ops.screen.screenshot(filepath=str(target))
        except TypeError:  # older Blender exposed a `full` flag
            bpy.ops.screen.screenshot(filepath=str(target), full=True)
    except Exception:
        return None
    return str(target) if target.exists() else None


class Print3DBridge:
    """One socket listener plus a bpy.timer that runs work on the main thread."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.requests: queue.Queue = queue.Queue()
        self._sock: socket.socket | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", self.port))
        self._sock.listen(4)
        self._sock.settimeout(0.5)
        threading.Thread(target=self._serve, name=ADDON_ID, daemon=True).start()
        bpy.app.timers.register(self._pump, first_interval=0.05, persistent=True)

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._sock.close()
        if bpy.app.timers.is_registered(self._pump):
            bpy.app.timers.unregister(self._pump)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self._sock.accept()
            except OSError:
                continue
            try:
                if client.getpeername()[0] != "127.0.0.1":
                    continue
                self._handle(client)
            finally:
                client.close()

    def _handle(self, client: socket.socket) -> None:
        reader = client.makefile("rb")
        line = reader.readline(1_000_000)
        try:
            request = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if request.get("action") == "ping":
            response = {
                "ok": True,
                "addon": ADDON_ID,
                "version": bpy.app.version_string,
                "file": bpy.data.filepath,
                "objects": _reply_objects(),
            }
        elif request.get("addon") != ADDON_ID or not _authorised(request):
            response = {"ok": False, "error": "invalid or missing token"}
        else:
            done, holder = threading.Event(), {}
            self.requests.put((request, done, holder))
            done.wait(timeout=float(request.get("timeout", 20)))
            response = holder.get("response") or {"ok": False, "error": "timed out"}
        client.sendall((json.dumps(response, default=str) + "\n").encode("utf-8"))

    def _pump(self) -> float | None:
        if self._stop.is_set():
            return None
        try:
            request, done, holder = self.requests.get_nowait()
        except queue.Empty:
            return 0.25
        try:
            response = _execute(request)
            if request.get("screenshot"):
                target = str(request.get("screenshot"))
                shot = _screenshot(target)
                if shot:
                    response["screenshot"] = shot
        finally:
            holder["response"] = response
            done.set()
        return 0.05


_BRIDGE: Print3DBridge | None = None


def register() -> None:
    global _BRIDGE, TOKEN
    TOKEN = _write_token()
    port = int(os.environ.get("PRINT3D_BLENDER_PORT", DEFAULT_PORT))
    _BRIDGE = Print3DBridge(port)
    _BRIDGE.start()


def unregister() -> None:
    global _BRIDGE, TOKEN
    if _BRIDGE is not None:
        _BRIDGE.stop()
        _BRIDGE = None
    if TOKEN:
        _remove_token()
    TOKEN = ""


if __name__ == "__main__":
    register()
