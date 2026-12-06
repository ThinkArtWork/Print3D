"""Run the STEP fit worker in a child interpreter.

Like :mod:`print3d.features`, the OCCT work happens in a short-lived process
so a malformed or expensive solid cannot take the MCP server down.  The
worker measures; the caller decides pass/fail with the declared checks.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import processes
from .cad import clean_env, read_result, tail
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
    bounded = processes.run_bounded(
        command, cwd=str(outdir), env=clean_env(), timeout=timeout_s
    )
    if bounded.start_error is not None:
        return FitResult(
            ok=False,
            error=f"could not start the fit interpreter {interpreter!r}: {bounded.start_error}",
            hint="Set config.cad.python to a Python with build123d/OCP installed.",
            duration_s=bounded.duration_s,
        )
    duration = bounded.duration_s
    exit_code = bounded.exit_code
    stderr = tail(bounded.stderr, MAX_OUTPUT_CHARS)
    payload = read_result(result_path)
    if bounded.timed_out:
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
