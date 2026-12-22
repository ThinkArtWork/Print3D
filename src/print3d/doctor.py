"""Environment doctor.

``print3d doctor`` answers one question: *can this installation do the work I
am about to ask of it?*  It is deliberately cheap and read-only: no network
probes, no file writes beyond what the workspace already created, and every
failed check carries the exact command that fixes it.

The checks reuse :mod:`print3d.capabilities` so doctor and the MCP
``capabilities`` tool can never disagree about what is installed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .capabilities import build_capabilities
from .config import LoadedConfig, Secrets
from .errors import error_payload
from .jobs import JobStore
from .registry import Registry
from .workspace import Workspace

PASS = "pass"
WARN = "warn"
FAIL = "fail"


def _check(
    check_id: str,
    status: str,
    detail: str,
    *,
    fix: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {"id": check_id, "status": status, "detail": detail}
    if fix:
        item["fix"] = fix
    return item


def _secrets_check(secrets: Secrets) -> dict[str, Any]:
    path = secrets.path
    if path is None or not Path(path).is_file():
        return _check(
            "secrets",
            PASS,
            "no secrets.json (only cloud/image providers need keys)",
        )
    if os.name == "posix":
        mode = Path(path).stat().st_mode & 0o777
        if mode & 0o077:
            return _check(
                "secrets",
                WARN,
                f"secrets.json is readable by other users (mode {mode:o})",
                fix=f"chmod 600 {path}",
            )
        return _check("secrets", PASS, f"secrets.json is private (mode {mode:o})")
    return _check("secrets", PASS, "secrets.json present")


def _cad_check(cad: dict[str, Any]) -> dict[str, Any]:
    if cad["available"]:
        return _check(
            "cad",
            PASS,
            f"build123d {cad['build123d']} in {cad['interpreter']}",
        )
    return _check(
        "cad",
        WARN,
        cad.get("reason") or "CAD backend unavailable",
        fix=cad.get("hint")
        or "Run `print3d engines install build123d`, then rerun `print3d doctor`",
    )


def _render_check(render: dict[str, Any]) -> dict[str, Any]:
    if render["available"]:
        return _check("blender", PASS, f"Blender at {render['executable']}")
    return _check(
        "blender",
        WARN,
        render.get("reason") or "Blender application not found",
        fix=render.get("hint") or "Install Blender, or set render.blender_path.",
    )


def _engines_check(caps: dict[str, Any]) -> list[dict[str, Any]]:
    """One check per optional engine: a missing engine is a warning, not a failure."""

    checks: list[dict[str, Any]] = []
    for engine in caps.get("engines") or []:
        name = engine["name"]
        if name == "build123d":
            continue  # the "cad" check above covers the default engine
        if engine["available"]:
            version = engine.get("version")
            checks.append(_check(f"engine:{name}", PASS, f"{name} {version}".strip()))
        else:
            checks.append(
                _check(
                    f"engine:{name}",
                    WARN,
                    engine.get("reason") or f"{name} is unavailable",
                    fix=engine.get("hint"),
                )
            )
    return checks


def _targets_check(loaded: LoadedConfig, caps: dict[str, Any]) -> list[dict[str, Any]]:
    slicers = caps.get("slicers") or []
    if not slicers:
        return [
            _check(
                "targets",
                WARN,
                "no slice target configured; slicing/printing are unavailable",
                fix="Add a target with `print3d config`, or use the default config "
                "`print3d init --force`.",
            )
        ]
    return [
        _check(
            f"target:{item['target']}",
            PASS if item["available"] else FAIL,
            f"{item['slicer']} for {item['printer_model']}"
            if item["available"]
            else ("; ".join(item["problems"]) or "target is not usable"),
            fix=None
            if item["available"]
            else "Fix slicer_path/profiles_root, or install OrcaSlicer.",
        )
        for item in slicers
    ]


def _printers_check(caps: dict[str, Any]) -> list[dict[str, Any]]:
    printers = caps.get("printers") or []
    if not printers:
        return [
            _check(
                "printers",
                WARN,
                "no printer configured; slicing works, sending does not",
                fix="Call printer(action='save') or add printers[] to config.json.",
            )
        ]
    return [
        _check(
            f"printer:{item['id']}",
            PASS if item["adapter_known"] else FAIL,
            f"{item['adapter']} at {item['base_url']}"
            if item["adapter_known"]
            else f"unknown adapter {item['adapter']!r}",
            fix=None
            if item["adapter_known"]
            else "Use one of: moonraker, octoprint, bambu_lan, prusalink, http.",
        )
        for item in printers
    ]


def _config_check(loaded: LoadedConfig) -> dict[str, Any]:
    if not loaded.exists:
        return _check(
            "config",
            WARN,
            "no config.json; built-in defaults are in use",
            fix="Run `print3d init` to write a starter config.",
        )
    if loaded.warnings:
        return _check(
            "config",
            WARN,
            "; ".join(loaded.warnings),
            fix="Read `print3d config` and fix the reported keys.",
        )
    return _check("config", PASS, f"config loaded from {loaded.path}")


def run_doctor(
    loaded: LoadedConfig,
    secrets: Secrets,
    workspace: Workspace,
    store: JobStore,
    registry: Registry,
) -> dict[str, Any]:
    """Return a JSON report; ``ok`` is false only when a check hard-fails."""

    caps = build_capabilities(loaded, secrets, registry)
    python_ok = sys.version_info >= (3, 11)
    workspace_ok = os.access(workspace.root, os.W_OK)
    checks: list[dict[str, Any]] = [
        _check(
            "python",
            PASS if python_ok else FAIL,
            f"Python {sys.version.split()[0]} ({sys.executable})",
            fix=None if python_ok else "Install Python 3.11 or newer.",
        ),
        _check("version", PASS, f"Print3D {__version__}"),
        _check(
            "workspace",
            PASS if workspace_ok else FAIL,
            str(workspace.root),
            fix=None if workspace_ok else "Fix permissions on the workspace directory.",
        ),
        _config_check(loaded),
        _secrets_check(secrets),
        _cad_check(caps["cad"]),
        _render_check(caps["render"]),
    ]
    checks.extend(_engines_check(caps))
    checks.extend(_targets_check(loaded, caps))
    checks.extend(_printers_check(caps))

    counts = {PASS: 0, WARN: 0, FAIL: 0}
    for item in checks:
        counts[item["status"]] += 1
    ok = counts[FAIL] == 0
    report: dict[str, Any] = {
        "ok": ok,
        "writes_performed": False,
        "version": __version__,
        "python": sys.version.split()[0],
        "workspace": str(workspace.root),
        "summary": counts,
        "checks": checks,
        "jobs": store.counts(),
    }
    if not ok:
        failed = ", ".join(item["id"] for item in checks if item["status"] == FAIL)
        report["hint"] = f"Fix the failing checks ({failed}), then rerun `print3d doctor`."
    return report


def doctor_from_error(exc: BaseException, workspace: Workspace) -> dict[str, Any]:
    """Minimal report when config/secrets cannot even be loaded."""

    payload = error_payload(exc)
    return {
        "ok": False,
        "writes_performed": False,
        "version": __version__,
        "workspace": str(workspace.root),
        "summary": {PASS: 0, WARN: 0, FAIL: 1},
        "checks": [
            _check(
                "config",
                FAIL,
                f"[{payload['code']}] {payload['message']}",
                fix=payload.get("hint") or "Run `print3d init` and fix config.json.",
            )
        ],
        "hint": "Fix config/secrets, then rerun `print3d doctor`.",
    }


__all__ = ["FAIL", "PASS", "WARN", "doctor_from_error", "run_doctor"]
