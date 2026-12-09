"""Run model scripts as external processes with limits, and report geometry.

The security model from the design doc applies here: an LLM-written script is
still untrusted code.  It is never imported into the Print3D process; it runs in a
child interpreter with a scrubbed environment, a CPU/wall-clock budget and a
size cap, and only the JSON it produced is read back.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import processes
from .errors import ErrorCode, InvalidArgument, NotFound
from .numbers import is_finite_number

WORKER = Path(__file__).with_name("cad_worker.py")
DEFAULT_TIMEOUT_S = 120.0
MAX_OUTPUT_CHARS = 4000

# Generated code gets an allowlisted environment, not a filtered copy of ours:
# a denylist of secret-looking names is one forgotten vendor prefix away from a
# leak, and a script only ever needs a handful of variables to run.
_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "USER",
    "LOGNAME",
    "SHELL",
    # Windows: the loader and every Win32 shell API need these; USERPROFILE is
    # what Path.expanduser("~") reads when HOME is unset.
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    # dynamic loaders: some installs (conda, Homebrew) need these to find OCP
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "DYLD_FALLBACK_LIBRARY_PATH",
    # fontconfig, used by build123d Text()
    "FONTCONFIG_PATH",
    "FONTCONFIG_FILE",
)


@dataclass(slots=True)
class RunResult:
    """Outcome of one ``model.py`` execution."""

    ok: bool
    exit_code: int | None = None
    duration_s: float = 0.0
    stdout: str = ""
    stderr: str = ""
    checks: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    timed_out: bool = False
    hint: str | None = None
    code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "duration_s": round(self.duration_s, 2),
            "stdout": self.stdout,
            "stderr": self.stderr,
            "checks": self.checks,
            "artifacts": self.artifacts,
            "error": self.error,
            "timed_out": self.timed_out,
            "hint": self.hint,
            "error_code": self.code,
        }

def tail(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text.strip()
    return "…" + text[-limit:].strip()


def clean_env(extra_deny: tuple[str, ...] = ()) -> dict[str, str]:
    """Return the minimal environment generated code is allowed to see.

    ``extra_deny`` stays accepted so callers can drop an allowlisted variable
    for one invocation; nothing outside :data:`_ENV_ALLOWLIST` is passed, and
    ``PYTHONPATH``/``PYTHONSTARTUP``/``PYTHONHOME`` never are.
    """

    denied = set(extra_deny)
    env: dict[str, str] = {
        key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ and key not in denied
    }
    env.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            # We decode every pipe as UTF-8 (see print3d.processes.child), so the
            # child is told to write UTF-8: on Windows a pipe defaults to the ANSI
            # code page, which would arrive here as replacement characters.
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "MPLBACKEND": "Agg",
            "PRINT3D_SANDBOX": "1",
        }
    )
    return env


def read_result(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def run_script(
    script: str | os.PathLike[str],
    *,
    workdir: str | os.PathLike[str] | None = None,
    input_step: str | os.PathLike[str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    python: str | None = None,
    max_output_chars: int = MAX_OUTPUT_CHARS,
) -> RunResult:
    """Execute ``script`` in a child interpreter and read back its geometry.

    ``python`` selects the CAD interpreter (defaults to the one running Print3D);
    set ``config.cad.python`` when ``build123d`` lives in another venv.
    ``input_step`` is an existing STEP file the script may import; the worker
    exposes it to the script as the string globals ``INPUT_STEP`` and
    ``INPUT_NAME`` (empty strings when no file was passed).
    """

    script_path = Path(script).expanduser().resolve()
    if not script_path.is_file():
        raise NotFound(
            f"model script not found: {script}",
            hint="Call write_script first, or pass an existing model.py path.",
        )
    if not is_finite_number(timeout_s) or timeout_s <= 0:
        raise InvalidArgument("timeout_s must be a positive finite number")
    input_path = Path(input_step).expanduser().resolve() if input_step else None
    if input_path is not None and not input_path.is_file():
        raise NotFound(
            f"input STEP not found: {input_step}",
            hint="Copy the file into the workspace, or pass an absolute path.",
        )

    outdir = Path(workdir).expanduser().resolve() if workdir else script_path.parent
    outdir.mkdir(parents=True, exist_ok=True)
    result_path = outdir / "result.json"
    result_path.unlink(missing_ok=True)

    interpreter = python or sys.executable
    command = [
        interpreter,
        "-I",
        "-B",
        str(WORKER),
        str(script_path),
        str(outdir),
        "--cpu-seconds",
        str(int(timeout_s) + 5),
    ]
    if input_path is not None:
        command += ["--input", str(input_path)]

    bounded = processes.run_bounded(
        command, cwd=str(outdir), env=clean_env(), timeout=timeout_s
    )
    if bounded.start_error is not None:
        return RunResult(
            ok=False,
            error=f"could not start the CAD interpreter {interpreter!r}: {bounded.start_error}",
            hint=(
                "Set config.cad.python to a Python with the CAD extra installed "
                "(`uv pip install 'print3d[cad]'`), or run `print3d doctor`."
            ),
            duration_s=bounded.duration_s,
        )
    duration = bounded.duration_s
    exit_code = bounded.exit_code
    stdout = tail(bounded.stdout, max_output_chars)
    stderr = tail(bounded.stderr, max_output_chars)
    payload = read_result(result_path)

    if bounded.timed_out:
        return RunResult(
            ok=False,
            exit_code=exit_code,
            duration_s=duration,
            stdout=stdout,
            stderr=stderr,
            timed_out=True,
            error=f"model script exceeded the {timeout_s:.0f}s budget",
            hint=(
                "Simplify the geometry or loosen config.cad.timeout_s; "
                "fillet/chamfer on dense edges is the usual culprit."
            ),
        )

    if payload is None:
        missing_cad = "No module named 'build123d'" in (stderr + stdout) or (
            "No module named \"build123d\"" in (stderr + stdout)
        )
        if missing_cad:
            return RunResult(
                ok=False,
                exit_code=exit_code,
                duration_s=duration,
                stdout=stdout,
                stderr=stderr,
                error=(
                    "build123d is missing from the CAD interpreter "
                    f"({interpreter!r}); the model was not executed"
                ),
                hint=(
                    "Install the CAD extra into that interpreter: "
                    "`uv pip install 'print3d[cad]'` (or `pip install 'print3d[cad]'`). "
                    "If config.cad.python points at a separate venv, install it there. "
                    "Run `print3d doctor` to check."
                ),
                code=ErrorCode.CAD_EXTRA_MISSING.value,
            )
        return RunResult(
            ok=False,
            exit_code=exit_code,
            duration_s=duration,
            stdout=stdout,
            stderr=stderr,
            error=(
                "the CAD interpreter exited without a result "
                f"(code {exit_code}); is build123d installed?"
            ),
            hint=(
                "Install the CAD extra into the CAD interpreter: "
                "`uv pip install 'print3d[cad]'`, or set config.cad.python to a venv "
                "that has it. Run `print3d doctor` to check."
            ),
        )

    return RunResult(
        ok=bool(payload.get("ok")),
        exit_code=exit_code,
        duration_s=duration,
        stdout=stdout,
        stderr=stderr,
        checks=dict(payload.get("checks") or {}),
        artifacts={k: str(v) for k, v in (payload.get("artifacts") or {}).items()},
        error=payload.get("error"),
    )


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "RunResult",
    "clean_env",
    "read_result",
    "run_script",
    "tail",
]
