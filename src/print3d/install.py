"""Install the Print3D MCP entry into common agent clients.

The command is deliberately dry-run by default: writing another application's
config is a privileged, easy-to-break operation.  ``--write`` backs the file up,
merges only the ``print3d`` entry and writes atomically.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import InvalidArgument, NotFound
from .workspace import atomic_write_text


@dataclass(frozen=True)
class Client:
    id: str
    name: str
    kind: str
    key: str = "mcpServers"
    format: str = "json"

    def config_path(self) -> Path | None:
        home = Path.home()
        if self.kind == "claude-desktop":
            if sys.platform == "darwin":
                return (
                    home
                    / "Library"
                    / "Application Support"
                    / "Claude"
                    / "claude_desktop_config.json"
                )
            if os.name == "nt":
                appdata = os.environ.get("APPDATA")
                return Path(appdata) / "Claude" / "claude_desktop_config.json" if appdata else None
            return home / ".config" / "Claude" / "claude_desktop_config.json"
        if self.kind == "cursor":
            return home / ".cursor" / "mcp.json"
        if self.kind == "gemini":
            return home / ".gemini" / "settings.json"
        if self.kind == "windsurf":
            return home / ".codeium" / "windsurf" / "mcp_config.json"
        if self.kind == "claude-code":
            return home / ".claude.json"
        if self.kind == "codex":
            return home / ".codex" / "config.toml"
        return None


CLIENTS: tuple[Client, ...] = (
    Client("claude-desktop", "Claude Desktop", "claude-desktop"),
    Client("cursor", "Cursor", "cursor"),
    Client("gemini", "Gemini CLI", "gemini"),
    Client("windsurf", "Windsurf", "windsurf"),
    Client("claude-code", "Claude Code", "claude-code"),
    Client("codex", "Codex CLI", "codex", key="mcp_servers", format="toml"),
)

_BY_ID = {client.id: client for client in CLIENTS}


def entry() -> dict[str, Any]:
    return {
        "command": shutil.which("print3d") or "print3d",
        "args": ["serve", "--stdio"],
    }


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InvalidArgument(
            f"cannot read {path}: {exc}",
            hint="Fix or move the file, or pass --path to a new config.",
        ) from None
    if not isinstance(data, dict):
        raise InvalidArgument(f"{path} is not a JSON object")
    return data


def _merge(data: dict[str, Any], *, key: str, remove: bool) -> tuple[dict[str, Any], str]:
    servers = data.get(key)
    if servers is None:
        servers = {}
    if not isinstance(servers, dict):
        raise InvalidArgument(
            f"the {key!r} key in the config is not an object",
            hint="Fix that key first; Print3D will not overwrite an unrelated config.",
        )
    if remove:
        if "print3d" not in servers:
            return data, "not present"
        servers.pop("print3d")
        if servers:
            data[key] = servers
        else:
            data.pop(key, None)
        return data, "removed"
    servers["print3d"] = entry()
    data[key] = servers
    return data, "installed"


_TOML_HEADER_RE = re.compile(r"^\s*\[\s*mcp_servers\s*\.\s*print3d\s*\]\s*(?:#.*)?$")
_TOML_TABLE_RE = re.compile(r"^\s*\[")


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise InvalidArgument(
            f"cannot read {path}: {exc}",
            hint="Fix or move the file, or pass --path to a new config.",
        ) from None


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_block() -> str:
    current = entry()
    args = ", ".join(_toml_string(str(item)) for item in current["args"])
    return (
        "[mcp_servers.print3d]\n"
        f"command = {_toml_string(str(current['command']))}\n"
        f"args = [{args}]\n"
    )


def _strip_toml_block(text: str) -> str:
    """Remove only ``[mcp_servers.print3d]`` and its keys."""
    lines = text.splitlines()
    out: list[str] = []
    removed = False
    index = 0
    while index < len(lines):
        if _TOML_HEADER_RE.match(lines[index]):
            removed = True
            index += 1
            while index < len(lines) and not _TOML_TABLE_RE.match(lines[index]):
                index += 1
            while out and not out[-1].strip():
                out.pop()
            continue
        out.append(lines[index])
        index += 1
    if not removed:
        return text
    return "\n".join(out).rstrip() + "\n"


def _install_toml(
    client: Client,
    target: Path,
    *,
    write: bool,
    remove: bool,
    force: bool,
) -> dict[str, Any]:
    text = target.read_text(encoding="utf-8") if target.is_file() else ""
    data = _load_toml(target)
    servers = data.get("mcp_servers")
    if servers is not None and not isinstance(servers, dict):
        raise InvalidArgument(
            f"{target}: {client.key!r} must be a table",
            hint="Fix the file, or pass --path to a different config.",
        )
    before = servers.get("print3d") if isinstance(servers, dict) else None
    if before and before != entry() and not remove:
        if write and not force:
            raise InvalidArgument(
                f"{target} already has a different print3d entry",
                hint="Re-run with --force to replace it, or --remove to delete it.",
                details={"path": str(target), "current": before},
            )
        if not write:
            return {
                "client": client.id,
                "name": client.name,
                "path": str(target),
                "action": "conflict",
                "entry": entry(),
                "current": before,
                "write": False,
                "hint": "Re-run with --write --force to replace it, or --remove to delete it.",
            }
    if remove:
        if not before:
            return {
                "client": client.id,
                "name": client.name,
                "path": str(target),
                "action": "not present",
                "entry": entry(),
                "write": write,
            }
        updated = _strip_toml_block(text)
        action = "removed"
    else:
        updated = _strip_toml_block(text)
        updated = updated.rstrip() + "\n\n" + _toml_block()
        action = "installed"
    try:
        parsed = tomllib.loads(updated)
    except tomllib.TOMLDecodeError as exc:
        raise InvalidArgument(
            f"refusing to write {target}: the result would not be valid TOML ({exc})",
            hint="Fix the file, or pass --path to a new config.",
        ) from None
    actual = (
        parsed.get(client.key, {}).get("print3d")
        if isinstance(parsed.get(client.key), dict)
        else None
    )
    if action == "removed":
        if actual:
            raise InvalidArgument(f"refusing to write {target}: the print3d entry survived removal")
    elif (
        not actual
        or actual.get("command") != entry()["command"]
        or actual.get("args") != entry()["args"]
    ):
        raise InvalidArgument(
            f"refusing to write {target}: the print3d entry could not be verified"
        )
    payload: dict[str, Any] = {
        "client": client.id,
        "name": client.name,
        "path": str(target),
        "action": action,
        "entry": entry(),
        "write": write,
    }
    if write:
        backup = _backup(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(target, updated, mode=0o600)
        payload["backup"] = str(backup) if backup else None
    return payload


def _backup(path: Path) -> Path | None:
    if not path.is_file():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.with_name(f"{path.name}.print3d-backup-{stamp}")
    shutil.copy2(path, backup)
    return backup


def plan_clients(*, path: str | None = None) -> list[dict[str, Any]]:
    rows = []
    for client in CLIENTS:
        config = Path(path).expanduser() if path else client.config_path()
        exists = bool(config and config.is_file())
        current = None
        if exists and config:
            try:
                data = _load_toml(config) if client.format == "toml" else _load(config)
                servers = data.get(client.key, {})
                current = servers.get("print3d") if isinstance(servers, dict) else None
            except InvalidArgument:
                current = "<unreadable>"
        rows.append(
            {
                "client": client.id,
                "name": client.name,
                "path": str(config) if config else None,
                "exists": exists,
                "installed": bool(current),
                "current": current,
                "detected": bool(config and (exists or config.parent.is_dir())),
            }
        )
    return rows


def install(
    client_id: str,
    *,
    path: str | None = None,
    write: bool = False,
    remove: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    try:
        client = _BY_ID[client_id]
    except KeyError:
        raise NotFound(
            f"unknown client {client_id!r}",
            hint=f"Use one of: {', '.join(_BY_ID)}.",
        ) from None
    target = Path(path).expanduser() if path else client.config_path()
    if target is None:
        raise InvalidArgument(
            f"cannot determine the {client.name} config path on this platform",
            hint="Pass --path explicitly.",
        )
    if client.format == "toml":
        return _install_toml(client, target, write=write, remove=remove, force=force)
    data = _load(target)
    servers = data.get(client.key, {})
    if not isinstance(servers, dict):
        raise InvalidArgument(
            f"{target}: {client.key!r} must be an object",
            hint="Fix the file, or pass --path to a different config.",
        )
    before = servers.get("print3d")
    if before and before != entry() and write and not remove and not force:
        raise InvalidArgument(
            f"{target} already has a different print3d entry",
            hint="Re-run with --force to replace it, or --remove to delete it.",
            details={"path": str(target), "current": before},
        )
    merged, action = _merge(data, key=client.key, remove=remove)
    payload: dict[str, Any] = {
        "client": client.id,
        "name": client.name,
        "path": str(target),
        "action": action,
        "entry": entry(),
        "write": write,
    }
    if write:
        backup = _backup(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(target, json.dumps(merged, indent=2) + "\n", mode=0o600)
        payload["backup"] = str(backup) if backup else None
    return payload


__all__ = ["CLIENTS", "Client", "entry", "install", "plan_clients"]
