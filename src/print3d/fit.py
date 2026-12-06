"""Run the STEP fit worker in a child interpreter.

Like :mod:`print3d.features`, the OCCT work happens in a short-lived process
so a malformed or expensive solid cannot take the MCP server down.  The
worker measures; the caller decides pass/fail with the declared checks.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import processes
from .cad import clean_env, kill_group, read_result, tail
from .errors import NotFound

WORKER = Path(__file__).with_name("fit_worker.py")
DEFAULT_TIMEOUT_S = 180.0
MAX_OUTPUT_CHARS = 4000


@dataclass
class FitResult:
    ok: bool
    payload: dict = field(default_factory=dict)
    duration_s: float = 0.0
    error: str | None = None
    hint: str | None = None
    stderr: str = ""


def run_fit(
    step_a: str | Path,
    step_b: str | Path,
    *,
    workdir: str | Path,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    python: str | None = None,
) -> FitResult:
    """Measure two STEP solids and return the worker payload."""

    first = Path(step_a).expanduser().resolve()
    second = Path(step_b).expanduser().resolve()
    for path in (first, second):
        if not path.is_file():
            raise NotFound(
                f"STEP file not found: {path}",
                hint="Build both revisions first; model_fit reads model.step.",
            )
    outdir = Path(workdir).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    result_path = outdir / "fit.json"
    result_path.unlink(missing_ok=True)

    interpreter = python or sys.executable
    command = [
        interpreter,
        "-I",
        "-B",
        str(WORKER),
        str(first),
        str(second),
        str(result_path),
    ]
    started = time.monotonic()
    timed_out = False
    stderr = ""
    exit_code: int | None = None
    try:
        with processes.child(command, cwd=str(outdir), env=clean_env()) as process:
            try:
                _stdout, stderr = process.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_group(process)
                _stdout, stderr = process.communicate()
            exit_code = process.returncode
    except OSError as exc:
        return FitResult(
            ok=False,
            error=f"could not start the fit interpreter {interpreter!r}: {exc}",
            hint="Set config.cad.python to a Python with build123d/OCP installed.",
            duration_s=time.monotonic() - started,
        )
    duration = time.monotonic() - started
    stderr = tail(stderr or "", MAX_OUTPUT_CHARS)
    payload = read_result(result_path)
    if timed_out:
        return FitResult(
            ok=False,
            error=f"fit measurement exceeded the {timeout_s:g}s budget",
            hint="Simplify the solids or raise config.cad.timeout_s.",
            duration_s=duration,
            stderr=stderr,
        )
    if payload is None:
        return FitResult(
            ok=False,
            error=(
                "the fit interpreter exited without a result "
                f"(code {exit_code}); is build123d/OCP installed?"
            ),
            hint=(
                'Install the CAD extra: uv pip install "print3d[cad]" (or pip), '
                "then run `print3d doctor`."
            ),
            duration_s=duration,
            stderr=stderr,
        )
    return FitResult(
        ok=bool(payload.get("ok")),
        payload=payload,
        duration_s=duration,
        error=payload.get("error"),
        hint=payload.get("hint"),
        stderr=stderr,
    )
