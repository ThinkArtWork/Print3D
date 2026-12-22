"""Explicit modelling-engine installs and the ``print3d engines`` report.

This is the only place that knows how to install an engine, and it is called
from the CLI only: neither server startup nor an MCP tool call installs
software as a side effect.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from typing import Any

from .cad import tail
from .capabilities import probe_engines, reset_capability_caches
from .config import LoadedConfig
from .errors import InvalidArgument
from .processes import run_bounded
from .registry import Registry

INSTALL_TIMEOUT_S = 900.0
_OUTPUT_TAIL = 2000
_FREECAD_URL = "https://www.freecad.org/downloads.php"
_BUILD123D_SPEC = "build123d>=0.9,<0.15"  # mirrors [project.optional-dependencies].cad


def _target_has_pip(python: str) -> bool:
    """Whether *python* (not the interpreter running Print3D) can run ``-m pip``."""

    if python == sys.executable:
        return importlib.util.find_spec("pip") is not None
    try:
        probe = subprocess.run(
            [
                python,
                "-c",
                "import importlib.util as u; raise SystemExit(0 if u.find_spec('pip') else 1)",
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def install_command(loaded: LoadedConfig, name: str) -> list[str] | None:
    """The explicit install/upgrade command for the engines we can automate.

    build123d is installed into the configured CAD interpreter, the same one a
    build launches, not necessarily the one running Print3D.
    """
    python = loaded.config.cad.python or sys.executable
    if name == "build123d":
        if _target_has_pip(python):
            return [python, "-m", "pip", "install", "--upgrade", _BUILD123D_SPEC]
        uv = shutil.which("uv")
        if uv:
            return [
                uv,
                "pip",
                "install",
                "--python",
                python,
                "--upgrade",
                _BUILD123D_SPEC,
            ]
        return None
    if name == "sculta":
        npm = shutil.which("npm")
        if npm:
            return [npm, "install", "--global", "sculta-3d"]
        return None
    return None


def engine_rows(loaded: LoadedConfig, registry: Registry) -> list[dict[str, Any]]:
    """Engine rows with version, executable path and an install command."""
    rows = probe_engines(loaded, registry, detail=True)
    for row in rows:
        if install_command(loaded, row["name"]) is not None:
            row["install"] = f"print3d engines install {row['name']}"
    return rows


def startup_notice(loaded: LoadedConfig, registry: Registry) -> str | None:
    """One stderr line when no engine is usable; ``None`` otherwise."""
    if any(row["available"] for row in probe_engines(loaded, registry)):
        return None
    return (
        "Print3D: no modelling engine is available. Run `print3d engines` to see what is missing."
    )


def install_engine(loaded: LoadedConfig, registry: Registry, name: str) -> dict[str, Any]:
    """Run an engine's explicit installer and report the new availability."""
    if name not in registry.names("cad"):
        raise InvalidArgument(
            f"unknown modelling engine {name!r}",
            hint="Run `print3d engines` to see the installed and configured engines.",
        )
    command = install_command(loaded, name)
    if command is None:
        if name == "freecad":
            raise InvalidArgument(
                "Print3D does not install FreeCAD automatically",
                hint=f"Install the FreeCAD application from {_FREECAD_URL}, then rerun `print3d engines`.",
            )
        raise InvalidArgument(
            f"Print3D has no automatic installer for {name!r}",
            hint="Install it with its own installer, then rerun `print3d engines`.",
        )

    bounded = run_bounded(command, timeout=INSTALL_TIMEOUT_S)
    reset_capability_caches()
    row = next(
        (item for item in probe_engines(loaded, registry) if item["name"] == name),
        None,
    )
    result: dict[str, Any] = {
        "ok": False,
        "writes_performed": True,
        "engine": name,
        "command": command,
        "exit_code": bounded.exit_code,
        "duration_s": round(bounded.duration_s, 2),
        "stdout_tail": tail(bounded.stdout, _OUTPUT_TAIL),
        "stderr_tail": tail(bounded.stderr, _OUTPUT_TAIL),
        "available": bool(row and row["available"]),
        "version": row.get("version") if row else None,
    }
    if bounded.start_error is not None:
        result["error"] = f"could not start {command[0]!r}: {bounded.start_error}"
        result["hint"] = "Install the package manager or fix PATH, then rerun the command."
    elif bounded.timed_out:
        result["error"] = f"the installer exceeded {INSTALL_TIMEOUT_S:.0f}s"
        result["hint"] = "Check the network, then rerun `print3d engines install`."
    elif bounded.exit_code != 0:
        result["error"] = f"the installer exited with code {bounded.exit_code}"
        result["hint"] = "Read stderr_tail below for the installer's reason."
    elif not result["available"]:
        result["error"] = "the installer finished but the engine is still unavailable"
        result["hint"] = (row or {}).get("hint") or (row or {}).get("reason")
    else:
        result["ok"] = True
    return result
