"""FreeCAD: the parametric B-rep engine driven through its command-line Python.

FreeCAD is a separate installation.  Print3D launches ``freecadcmd`` with
:mod:`print3d.freecad_worker`, which executes the user script with FreeCAD's own
``Part`` / ``Sketcher`` modules, asks ``build_part()`` for a shape and exports
``model.stl`` / ``model.step``.  This module finds the executable, gates the
source, stages the request and turns the worker's ``result.json`` into Print3D's
:class:`print3d.cad.RunResult`.
"""

from __future__ import annotations

import ast
import functools
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import cad, processes, script_policy
from .config import LoadedConfig
from .engines import EngineInfo
from .errors import InvalidArgument

ENGINE = "freecad"
WORKER = Path(__file__).with_name("freecad_worker.py")
INSTALL_HINT = (
    "Install FreeCAD so `freecadcmd` is on PATH, or set cad.freecad_path to its "
    "FreeCADCmd executable (on macOS the app's Resources/bin/freecadcmd is found "
    "automatically); `print3d capabilities` shows the probe."
)
_VERSION_TIMEOUT_S = 20.0
_VERSION_RE = re.compile(r"FreeCAD\s+(\d+(?:\.\d+)+)")

FREECAD_ALLOWED_MODULES = frozenset(
    {
        "FreeCAD",
        "Part",
        "Sketcher",
        "Draft",
        "Mesh",
        "MeshPart",
        "Import",
        "ImportGui",
        "PartDesign",
        "BOPTools",
        "math",
    }
)
_FREECAD_MODULES = FREECAD_ALLOWED_MODULES - {"math"}


def _mac_candidates():
    """Standard macOS app layouts, including version-suffixed app bundles."""
    for root in (Path("/Applications"), Path.home() / "Applications"):
        try:
            apps = sorted(root.glob("FreeCAD*.app"))
        except OSError:  # pragma: no cover - unreadable Applications directory
            continue
        for app in apps:
            yield app / "Contents/Resources/bin/freecadcmd"
            yield app / "Contents/MacOS/FreeCADCmd"
            yield app / "Contents/MacOS/freecadcmd"


def find_freecad(configured: str | None) -> Path | None:
    """Return the configured/found FreeCAD command-line executable, or None."""
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
        found = shutil.which(configured)
        if found:
            return Path(found).resolve()
        raise InvalidArgument(
            f"FreeCAD executable not found at {configured}",
            hint="Set cad.freecad_path to the FreeCADCmd/freecadcmd executable.",
        )
    for name in ("freecadcmd", "FreeCADCmd", "FreeCADCmd.exe", "freecadcmd.exe"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    for candidate in _mac_candidates():
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
    return None


@functools.lru_cache(maxsize=8)
def _cached_version(executable: str, mtime_ns: int, size: int) -> str:
    # mtime_ns/size are only the cache key for the executable's identity.
    del mtime_ns, size
    try:
        # FreeCAD writes user data below $FREECAD_USER_HOME; keep that out of
        # the real profile (and inside a directory the sandbox can write).
        with tempfile.TemporaryDirectory(prefix="print3d-freecad-probe-") as home:
            env = dict(cad.clean_env())
            env["FREECAD_USER_HOME"] = home
            done = processes.run_capture(
                [executable, "--version"], timeout=_VERSION_TIMEOUT_S, env=env
            )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode != 0:
        return ""
    match = _VERSION_RE.search((done.stdout or "") + "\n" + (done.stderr or ""))
    return match.group(1) if match else ""


def freecad_version(executable: Path) -> str:
    """Run ``freecadcmd --version`` once per executable identity."""
    try:
        stat = executable.stat()
    except OSError:
        return ""
    return _cached_version(str(executable), stat.st_mtime_ns, stat.st_size)


def clear_freecad_caches() -> None:
    _cached_version.cache_clear()


def probe_freecad(cfg: LoadedConfig) -> dict[str, Any]:
    """Read-only availability record for capabilities / route."""
    try:
        executable = find_freecad(cfg.config.cad.freecad_path)
    except InvalidArgument as exc:
        return {
            "available": False,
            "executable": None,
            "version": None,
            "reason": str(exc),
            "hint": exc.hint,
        }
    if executable is None:
        return {
            "available": False,
            "executable": None,
            "version": None,
            "reason": "FreeCAD command-line executable not found",
            "hint": INSTALL_HINT,
        }
    version = freecad_version(executable)
    if not version:
        return {
            "available": False,
            "executable": str(executable),
            "version": None,
            "reason": f"could not read the version of {executable}",
            "hint": "Reinstall FreeCAD or point cad.freecad_path at a working FreeCADCmd executable.",
        }
    return {
        "available": True,
        "executable": str(executable),
        "version": version,
        "reason": None,
        "hint": None,
    }


def check_freecad(source: str) -> dict[str, Any]:
    """Gate a FreeCAD Python script before it is stored or executed."""
    issues: list[script_policy.Issue] = []
    if not source.strip():
        issues.append(script_policy.Issue("error", "script must not be empty"))
    elif len(source.encode("utf-8")) > script_policy.MAX_SCRIPT_BYTES:
        issues.append(
            script_policy.Issue(
                "error", f"script is larger than {script_policy.MAX_SCRIPT_BYTES} bytes"
            )
        )
    else:
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            issues.append(
                script_policy.Issue("error", f"script does not parse: {exc.msg}", line=exc.lineno)
            )
        else:
            issues.extend(
                script_policy.access_issues(
                    tree,
                    allowed_modules=FREECAD_ALLOWED_MODULES,
                    import_message="imports in a FreeCAD model script are limited to {module}",
                )
            )
            has_build_part = False
            has_freecad = False
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    has_freecad |= any(
                        alias.name.split(".")[0] in _FREECAD_MODULES for alias in node.names
                    )
                elif isinstance(node, ast.ImportFrom):
                    has_freecad |= (node.module or "").split(".")[0] in _FREECAD_MODULES
                elif isinstance(node, ast.FunctionDef) and node.name == "build_part":
                    has_build_part = True
            if not has_build_part:
                issues.append(script_policy.Issue("error", "script must define build_part()"))
            if not has_freecad:
                issues.append(
                    script_policy.Issue(
                        "error",
                        "script must import a FreeCAD module (FreeCAD, Part, Sketcher, ...)",
                    )
                )
    return script_policy.summarise(issues)


class FreecadEngine:
    """FreeCAD's command-line Python, driven with one script per revision."""

    info = EngineInfo(name=ENGINE)

    def __init__(self, cfg: LoadedConfig) -> None:
        self._cfg = cfg

    def check(self, source: str) -> dict[str, Any]:
        return check_freecad(source)

    def probe(self) -> dict[str, Any]:
        return probe_freecad(self._cfg)

    def build(
        self,
        source_path: Path,
        workdir: Path,
        *,
        input_step: Path | None = None,
        timeout_s: float = cad.DEFAULT_TIMEOUT_S,
    ) -> cad.RunResult:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise InvalidArgument("timeout_s must be a positive finite number")
        try:
            executable = find_freecad(self._cfg.config.cad.freecad_path)
        except InvalidArgument as exc:
            return cad.RunResult(ok=False, error=str(exc), hint=exc.hint)
        if executable is None:
            return cad.RunResult(ok=False, error="FreeCAD is not installed", hint=INSTALL_HINT)
        input_path = Path(input_step).expanduser().resolve() if input_step else None
        if input_path is not None and not input_path.is_file():
            return cad.RunResult(ok=False, error=f"STEP input not found: {input_path}")

        outdir = Path(workdir).expanduser().resolve()
        outdir.mkdir(parents=True, exist_ok=True)
        stl = outdir / "model.stl"
        step = outdir / "model.step"
        stl.unlink(missing_ok=True)
        step.unlink(missing_ok=True)
        request_path = outdir / ".freecad_request.json"
        result_path = outdir / "result.json"
        result_path.unlink(missing_ok=True)
        request = {
            "script": str(Path(source_path).expanduser().resolve()),
            "workdir": str(outdir),
            "input_step": str(input_path) if input_path else None,
            "result": str(result_path),
        }
        request_path.write_text(json.dumps(request), encoding="utf-8")

        home = outdir / ".freecad-home"
        home.mkdir(exist_ok=True)
        env = dict(cad.clean_env())
        env["FREECAD_USER_HOME"] = str(home)
        env["PRINT3D_FREECAD_REQUEST"] = str(request_path)
        bounded = processes.run_bounded(
            [str(executable), str(WORKER)],
            cwd=str(outdir),
            env=env,
            timeout=timeout_s,
            limits=True,
        )
        base: dict[str, Any] = {
            "exit_code": bounded.exit_code,
            "duration_s": bounded.duration_s,
            "stdout": cad.tail(bounded.stdout, cad.MAX_OUTPUT_CHARS),
            "stderr": cad.tail(bounded.stderr, cad.MAX_OUTPUT_CHARS),
        }
        if bounded.start_error is not None:
            return cad.RunResult(
                ok=False,
                error=f"could not start FreeCAD {str(executable)!r}: {bounded.start_error}",
                hint="Check cad.freecad_path or put freecadcmd on PATH; `print3d capabilities` shows the probe.",
                **base,
            )
        if bounded.timed_out:
            return cad.RunResult(
                ok=False,
                timed_out=True,
                error=f"model script exceeded the {timeout_s:.0f}s budget",
                hint="Raise cad.timeout_s in config.json if the model needs longer.",
                **base,
            )
        if bounded.cancelled:
            return cad.RunResult(ok=False, error="the FreeCAD build was cancelled", **base)

        payload: Any = None
        if result_path.is_file():
            try:
                payload = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                payload = None
        if not isinstance(payload, dict):
            if bounded.exit_code not in (0, None):
                return cad.RunResult(
                    ok=False,
                    error=processes.exit_description(bounded.exit_code, "FreeCAD"),
                    hint="Check that FreeCADCmd works (`freecadcmd --version`); `print3d capabilities` shows the probe.",
                    **base,
                )
            return cad.RunResult(
                ok=False,
                error="FreeCAD exited without a result",
                hint="Check that FreeCADCmd works (`freecadcmd --version`); `print3d capabilities` shows the probe.",
                **base,
            )
        if bounded.exit_code not in (0, None):
            return cad.RunResult(
                ok=False,
                error=str(payload.get("error") or "")
                or processes.exit_description(bounded.exit_code, "FreeCAD"),
                **base,
            )
        if not payload.get("ok"):
            return cad.RunResult(
                ok=False,
                error=str(payload.get("error") or "FreeCAD rejected the script"),
                **base,
            )
        if not stl.is_file():
            return cad.RunResult(
                ok=False, error="FreeCAD reported success but wrote no model.stl", **base
            )
        artifacts = {"stl": str(stl)}
        if step.is_file():
            artifacts["step"] = str(step)
        checks = payload.get("checks")
        return cad.RunResult(
            ok=True, checks=checks if isinstance(checks, dict) else {}, artifacts=artifacts, **base
        )


def create_freecad_engine(cfg: LoadedConfig) -> FreecadEngine:
    return FreecadEngine(cfg)
