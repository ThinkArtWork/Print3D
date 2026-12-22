"""Third-party modelling engines declared in ``config.json``.

An entry under ``cad.engines`` names an external program that speaks the
``print3d-engine/1`` JSON protocol.  Print3D writes one request to a temporary
file and runs::

    <command...> <request.json>

The program prints one JSON object on stdout (diagnostics go to stderr):

``probe``
    ``{"action": "probe"}`` → ``{"available": true}`` or
    ``{"available": false, "reason": "...", "hint": "..."}``.
``check``
    Adds ``"source"`` → ``{"ok": true, "errors": [], "warnings": []}``.
``build``
    Adds ``"source_path"``, ``"workdir"``, ``"input_step"`` (or null) and
    ``"timeout_s"``; writes ``workdir/model.stl`` (and ``model.step`` when it
    can) → ``{"ok": true, "checks": {...}}``.

Every request also carries ``"protocol": "print3d-engine/1"``.  See MANUAL 5.8.
"""

from __future__ import annotations

import functools
import json
import math
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from . import cad, processes, script_policy
from .config import EngineSettings, LoadedConfig
from .engines import EngineInfo
from .errors import ConfigError, InvalidArgument
from .registry import Registry

PROTOCOL = "print3d-engine/1"
_CONTROL_TIMEOUT_S = 15.0
_PROBE_TTL_S = 60.0
_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_probe_cache: dict[tuple[str, tuple[str, ...]], tuple[float, dict[str, Any]]] = {}


def clear_configured_engine_caches() -> None:
    _probe_cache.clear()


def _req(action: str, **fields: Any) -> dict[str, Any]:
    return {"protocol": PROTOCOL, "action": action, **fields}


def _resolve_command(command: list[str]) -> list[str]:
    """Anchor relative executable/script paths before build chdirs to its workdir."""

    resolved = list(command)
    for index, part in enumerate(resolved):
        if part.startswith("-"):
            continue
        path = Path(part).expanduser()
        if path.is_file():
            resolved[index] = str(path.resolve())
    return resolved


def _call(
    command: list[str],
    request: dict[str, Any],
    *,
    timeout_s: float,
    cwd: Path | None = None,
) -> processes.Bounded:
    with tempfile.TemporaryDirectory(prefix="print3d-engine-") as tmp:
        request_path = Path(tmp) / "request.json"
        request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        return processes.run_bounded(
            [*command, str(request_path)],
            cwd=str(cwd) if cwd is not None else None,
            env=cad.clean_env(),
            timeout=timeout_s,
            limits=True,
        )


def _reply(bounded: processes.Bounded) -> tuple[dict[str, Any] | None, str | None]:
    """Return ``(payload, error)`` from one protocol call.

    A missing/broken reply is reported as a plain sentence the caller can put
    on a RunResult or a check issue.
    """

    if bounded.start_error is not None:
        return None, f"could not start the engine: {bounded.start_error}"
    if bounded.timed_out:
        return None, "the engine did not answer in time"
    if bounded.cancelled:
        return None, "the engine was cancelled"
    try:
        payload: Any = json.loads(bounded.stdout)
    except ValueError:
        payload = None
    if bounded.exit_code not in (0, None):
        detail = ""
        if isinstance(payload, dict):
            detail = str(payload.get("error") or payload.get("reason") or "").strip()
        message = processes.exit_description(bounded.exit_code, "the engine")
        return None, f"{message}: {detail}" if detail else message
    if payload is None:
        return None, "the engine exited without a JSON result"
    if not isinstance(payload, dict):
        return None, "the engine returned JSON that is not an object"
    return payload, None


def _issues(value: Any, severity: str) -> list[dict[str, Any]]:
    """Normalise an engine's ``errors``/``warnings`` list to Print3D issue dicts."""

    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            result.append({"severity": severity, "message": item.strip()})
        elif isinstance(item, dict) and str(item.get("message", "")).strip():
            row = dict(item)
            row["severity"] = str(row.get("severity") or severity)
            result.append(row)
    return result


class ConfiguredEngine:
    """One engine entry from ``cad.engines``, driven through its command."""

    def __init__(self, name: str, settings: EngineSettings, cfg: LoadedConfig) -> None:
        self.name = name
        # The build runs with cwd=<workdir>; a relative command path that probed fine
        # from the caller's cwd would otherwise vanish after the chdir.
        self._command = _resolve_command(list(settings.command))
        self.info = EngineInfo(
            name=name, parametric=settings.parametric, step_input=settings.step_input
        )

    def check(self, source: str) -> dict[str, Any]:
        if not source.strip():
            return {
                "ok": False,
                "errors": [{"severity": "error", "message": "script must not be empty"}],
                "warnings": [],
            }
        if len(source.encode("utf-8")) > script_policy.MAX_SCRIPT_BYTES:
            message = f"script is larger than {script_policy.MAX_SCRIPT_BYTES} bytes"
            return {
                "ok": False,
                "errors": [{"severity": "error", "message": message}],
                "warnings": [],
            }
        bounded = _call(
            self._command,
            _req("check", source=source),
            timeout_s=_CONTROL_TIMEOUT_S,
        )
        payload, error = _reply(bounded)
        if payload is None:
            message = f"{self.name} check failed: {error}"
            return {
                "ok": False,
                "errors": [{"severity": "error", "message": message}],
                "warnings": [],
            }
        errors = _issues(payload.get("errors"), "error")
        warnings = _issues(payload.get("warnings"), "warning")
        if not payload.get("ok") and not errors:
            message = str(payload.get("error") or f"{self.name} rejected the script")
            errors = [{"severity": "error", "message": message}]
        return {
            "ok": bool(payload.get("ok")) and not errors,
            "errors": errors,
            "warnings": warnings,
        }

    def probe(self) -> dict[str, Any]:
        key = (self.name, tuple(self._command))
        cached = _probe_cache.get(key)
        if cached is not None and time.monotonic() < cached[0]:
            return cached[1]
        record: dict[str, Any]
        try:
            bounded = _call(self._command, _req("probe"), timeout_s=_CONTROL_TIMEOUT_S)
        except OSError as exc:
            record = {
                "available": False,
                "reason": f"could not start the engine: {exc}",
                "hint": None,
            }
        else:
            payload, error = _reply(bounded)
            if payload is None:
                record = {"available": False, "reason": error, "hint": None}
            elif payload.get("available"):
                record = {"available": True, "version": payload.get("version")}
            else:
                record = {
                    "available": False,
                    "reason": str(payload.get("reason") or f"{self.name} is not available"),
                    "hint": payload.get("hint"),
                }
        if record.get("available"):
            _probe_cache[key] = (time.monotonic() + _PROBE_TTL_S, record)
        else:
            # An unavailable engine is not cached: the user may install it (or
            # fix its command) while the server is still running.
            _probe_cache.pop(key, None)
        return record

    def build(
        self,
        source_path: Path,
        workdir: Path,
        *,
        input_step: Path | None = None,
        timeout_s: float = cad.DEFAULT_TIMEOUT_S,
    ) -> cad.RunResult:
        if input_step is not None and not self.info.step_input:
            return cad.RunResult(
                ok=False,
                error=f"The {self.name} engine cannot import STEP input",
                hint="Call model_build without input=, or declare step_input=true in cad.engines.",
            )
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise InvalidArgument("timeout_s must be a positive finite number")
        outdir = Path(workdir).expanduser().resolve()
        outdir.mkdir(parents=True, exist_ok=True)
        stl = outdir / "model.stl"
        step = outdir / "model.step"
        stl.unlink(missing_ok=True)
        step.unlink(missing_ok=True)
        request = _req(
            "build",
            source_path=str(Path(source_path).expanduser().resolve()),
            workdir=str(outdir),
            input_step=str(Path(input_step).expanduser().resolve()) if input_step else None,
            timeout_s=timeout_s,
        )
        bounded = _call(self._command, request, timeout_s=timeout_s, cwd=outdir)
        base: dict[str, Any] = {
            "exit_code": bounded.exit_code,
            "duration_s": bounded.duration_s,
            "stdout": cad.tail(bounded.stdout, cad.MAX_OUTPUT_CHARS),
            "stderr": cad.tail(bounded.stderr, cad.MAX_OUTPUT_CHARS),
        }
        if bounded.start_error is not None:
            return cad.RunResult(
                ok=False,
                error=f"could not start the {self.name} engine {self._command[0]!r}: {bounded.start_error}",
                hint=f"Check cad.engines.{self.name}.command; `print3d capabilities` shows the probe.",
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
            return cad.RunResult(ok=False, error=f"the {self.name} build was cancelled", **base)
        payload, error = _reply(bounded)
        if payload is None:
            return cad.RunResult(ok=False, error=f"{self.name}: {error}", **base)
        if not payload.get("ok"):
            return cad.RunResult(
                ok=False,
                error=str(payload.get("error") or f"{self.name} rejected the script"),
                hint=str(payload["hint"]) if payload.get("hint") else None,
                **base,
            )
        if not stl.is_file():
            return cad.RunResult(
                ok=False,
                error=f"{self.name} reported success but wrote no model.stl",
                hint="The engine must write <workdir>/model.stl before answering ok.",
                **base,
            )
        artifacts = {"stl": str(stl)}
        if step.is_file():
            artifacts["step"] = str(step)
        checks = payload.get("checks")
        return cad.RunResult(
            ok=True,
            checks=checks if isinstance(checks, dict) else {},
            artifacts=artifacts,
            **base,
        )


def register_configured_engines(registry: Registry, loaded: LoadedConfig) -> None:
    """Register every ``cad.engines`` entry on top of the built-in engines."""

    for name, settings in loaded.config.cad.engines.items():
        if not _NAME_RE.match(name):
            raise ConfigError(
                f"Invalid modelling engine name: {name!r} in cad.engines",
                hint="Use lowercase letters, digits, '-' or '_' (at most 32 characters), starting with a letter.",
            )
        if registry.has("cad", name):
            raise ConfigError(
                f"Modelling engine name {name!r} in cad.engines is already a built-in engine",
                hint="Pick another name for the configured engine.",
            )
        registry.register(
            "cad",
            name,
            functools.partial(ConfiguredEngine, name, settings),
        )
