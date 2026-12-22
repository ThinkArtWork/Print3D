"""Sculta (formerly Forma): the external polyhedral modelling engine.

Sculta is a separate program.  Print3D hands it one ``.sculta`` script and the
CLI writes ``model.stl`` / ``model.step`` itself; this module finds the
executable, gates the source, runs ``sculta eval`` in a subprocess and turns
its JSON observation into Print3D's :class:`print3d.cad.RunResult`.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import cad, processes, script_policy
from .config import LoadedConfig
from .engines import EngineInfo
from .errors import InvalidArgument

ENGINE = "sculta"
INSTALL_HINT = (
    "Install the Sculta CLI (`npm install -g sculta-3d`) so `sculta` is on PATH, "
    "or set cad.sculta_path to the executable; `print3d capabilities` shows the probe."
)
_VERSION_TIMEOUT_S = 15.0
_VERSION_RE = re.compile(r"\b(\d+\.\d+\.\d+)\b")


def find_sculta(configured: str | None) -> Path | None:
    """Return the configured/found Sculta executable, or None if not installed."""
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
        found = shutil.which(configured)
        if found:
            return Path(found).resolve()
        raise InvalidArgument(
            f"Sculta CLI not found at {configured}",
            hint="Set cad.sculta_path to the sculta executable or install sculta-3d.",
        )
    found = shutil.which("sculta")
    return Path(found).resolve() if found else None


@functools.lru_cache(maxsize=8)
def _cached_version(executable: str, mtime_ns: int, size: int) -> str:
    # mtime_ns/size are only the cache key for the executable's identity.
    del mtime_ns, size
    try:
        done = processes.run_capture(
            [executable, "--version"], timeout=_VERSION_TIMEOUT_S, env=cad.clean_env()
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode != 0:
        return ""
    match = _VERSION_RE.search(done.stdout or "")
    return match.group(1) if match else ""


def sculta_version(executable: Path) -> str:
    """Run ``sculta --version`` once per executable identity."""
    try:
        stat = executable.stat()
    except OSError:
        return ""
    return _cached_version(str(executable), stat.st_mtime_ns, stat.st_size)


def clear_sculta_caches() -> None:
    _cached_version.cache_clear()


def probe_sculta(cfg: LoadedConfig) -> dict[str, Any]:
    """Read-only availability record for capabilities / route."""
    try:
        executable = find_sculta(cfg.config.cad.sculta_path)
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
            "reason": "Sculta CLI not found",
            "hint": INSTALL_HINT,
        }
    version = sculta_version(executable)
    if not version:
        return {
            "available": False,
            "executable": str(executable),
            "version": None,
            "reason": f"could not read the version of {executable}",
            "hint": "Reinstall sculta-3d or point cad.sculta_path at a working sculta executable.",
        }
    return {
        "available": True,
        "executable": str(executable),
        "version": version,
        "reason": None,
        "hint": None,
    }


def check_sculta(source: str) -> dict[str, Any]:
    """The cheap source gate; syntax and geometry are Sculta's job."""
    issues: list[script_policy.Issue] = []
    if not source.strip():
        issues.append(script_policy.Issue("error", "script must not be empty"))
    elif len(source.encode("utf-8")) > script_policy.MAX_SCRIPT_BYTES:
        issues.append(
            script_policy.Issue(
                "error", f"script is larger than {script_policy.MAX_SCRIPT_BYTES} bytes"
            )
        )
    return script_policy.summarise(issues)


def _number(value: Any) -> float | None:
    try:
        return round(float(value), 3) + 0.0
    except (TypeError, ValueError):
        return None


def _checks(part: dict[str, Any]) -> dict[str, Any]:
    """Map Sculta's part statistics onto the checks shape tools already read."""
    checks: dict[str, Any] = {}
    for key, source in (
        ("bbox_mm", "size"),
        ("bbox_min_mm", "bbox_min"),
        ("bbox_max_mm", "bbox_max"),
    ):
        raw = part.get(source)
        if isinstance(raw, list) and len(raw) == 3:
            checks[key] = [_number(value) for value in raw]
    volume = _number(part.get("volume"))
    if volume is not None:
        checks["volume_mm3"] = volume
        checks["volume_cm3"] = _number(volume / 1000)
    checks["faces"] = part.get("faces")
    checks["solids"] = part.get("components")
    checks["triangles"] = part.get("tris")
    checks["degenerate_triangles"] = part.get("degenerate_faces")
    checks["boundary_edges"] = part.get("boundary_edges")
    checks["nonmanifold_edges"] = part.get("non_manifold_edges")
    watertight = (
        bool(part.get("watertight"))
        and not part.get("boundary_edges")
        and not part.get("non_manifold_edges")
    )
    checks["watertight"] = watertight
    checks["is_valid"] = watertight
    return checks


def _observation(stdout: str) -> dict[str, Any] | None:
    """The JSON object sculta prints for ``--json`` (possibly after chatter)."""
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and "ok" in data:
                return data
    return None


class ScultaEngine:
    """The external polyhedral engine, driven through the ``sculta`` CLI."""

    info = EngineInfo(name=ENGINE, parametric=False, step_input=False)

    def __init__(self, cfg: LoadedConfig) -> None:
        self._cfg = cfg

    def check(self, source: str) -> dict[str, Any]:
        return check_sculta(source)

    def probe(self) -> dict[str, Any]:
        return probe_sculta(self._cfg)

    def build(
        self,
        source_path: Path,
        workdir: Path,
        *,
        input_step: Path | None = None,
        timeout_s: float = cad.DEFAULT_TIMEOUT_S,
    ) -> cad.RunResult:
        if input_step is not None:
            return cad.RunResult(
                ok=False,
                error="The sculta engine cannot import STEP input",
                hint="Call model_build without input=, or use build123d for STEP imports.",
            )
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise InvalidArgument("timeout_s must be a positive finite number")
        try:
            executable = find_sculta(self._cfg.config.cad.sculta_path)
        except InvalidArgument as exc:
            return cad.RunResult(ok=False, error=str(exc), hint=exc.hint)
        if executable is None:
            return cad.RunResult(ok=False, error="Sculta CLI is not installed", hint=INSTALL_HINT)
        outdir = Path(workdir).expanduser().resolve()
        outdir.mkdir(parents=True, exist_ok=True)
        stl = outdir / "model.stl"
        step = outdir / "model.step"
        stl.unlink(missing_ok=True)
        step.unlink(missing_ok=True)
        command = [
            str(executable),
            "eval",
            "--strict",
            "--unit",
            "mm",
            "--json",
            "--out",
            f"{stl},{step}",
            str(Path(source_path).expanduser().resolve()),
        ]
        bounded = processes.run_bounded(
            command, cwd=str(outdir), env=cad.clean_env(), timeout=timeout_s, limits=True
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
                error=f"could not start the Sculta CLI {str(executable)!r}: {bounded.start_error}",
                hint="Check cad.sculta_path or put sculta on PATH; `print3d capabilities` shows the probe.",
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
            return cad.RunResult(ok=False, error="the Sculta build was cancelled", **base)
        payload = _observation(bounded.stdout)
        if bounded.exit_code not in (0, None):
            if isinstance(payload, dict) and payload.get("error"):
                return cad.RunResult(ok=False, error=str(payload["error"]), **base)
            return cad.RunResult(
                ok=False,
                error=processes.exit_description(bounded.exit_code, "sculta"),
                hint="Check that the Sculta CLI is working (`sculta --version`).",
                **base,
            )
        if payload is None:
            return cad.RunResult(
                ok=False,
                error="sculta exited without a JSON result",
                hint="Check that the Sculta CLI is working (`sculta --version`).",
                **base,
            )
        if not payload.get("ok"):
            return cad.RunResult(
                ok=False,
                error=str(payload.get("error") or "sculta rejected the script"),
                **base,
            )
        parts = payload.get("parts")
        if not isinstance(parts, dict) or len(parts) != 1:
            count = len(parts) if isinstance(parts, dict) else 0
            return cad.RunResult(
                ok=False,
                error="sculta produced no parts"
                if count == 0
                else f"sculta produced {count} parts; model_build stores one part per revision",
                hint="Combine the shapes into one part, or leave one top-level expression.",
                **base,
            )
        part = next(iter(parts.values()))
        if not stl.is_file():
            return cad.RunResult(
                ok=False, error="sculta reported success but wrote no model.stl", **base
            )
        artifacts = {"stl": str(stl)}
        if step.is_file():
            artifacts["step"] = str(step)
        return cad.RunResult(
            ok=True,
            checks=_checks(part) if isinstance(part, dict) else {},
            artifacts=artifacts,
            **base,
        )


def create_sculta_engine(cfg: LoadedConfig) -> ScultaEngine:
    return ScultaEngine(cfg)
