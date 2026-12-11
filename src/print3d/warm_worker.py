"""Zygote process that keeps the CAD stack imported and forks one child per job.

Every cold :mod:`print3d.cad_worker` run pays ~1.9 s to import build123d/OCP
while the geometry itself usually takes milliseconds.  This script is started
once by :mod:`print3d.warm_pool` with the CAD interpreter (``python -I -B``),
imports the heavy stack, and then serves a line-oriented protocol on stdin:
each request forks a child that runs the real worker exactly like a cold start,
and the zygote reports the child's exit code.

The security model is unchanged: untrusted model code still runs in a separate
process, with the worker's own rlimits, in the requested working directory, with
its stdout/stderr redirected to files and the scrubbed environment inherited
from the zygote.  The zygote itself never imports user code.

Self-contained on purpose — it runs in the CAD interpreter, which may not be the
interpreter running the MCP server, so it cannot import ``print3d``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import select
import signal
import sys
import time
import traceback

#: Where a running child pid is recorded so a signal handler can kill it.
_CURRENT_PID: int | None = None


def _reply(payload: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def _kill_tree(pid: int) -> None:
    """Kill the child's process group when it owns one, else just the child."""

    try:
        pgid = os.getpgid(pid)
    except OSError:
        pgid = None
    if pgid == pid:
        with contextlib.suppress(OSError):
            os.killpg(pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


def _kill_child() -> None:
    pid = _CURRENT_PID
    if pid is None:
        return
    _kill_tree(pid)
    with contextlib.suppress(OSError):
        os.waitpid(pid, 0)


def _on_signal(signum: int, _frame: object) -> None:  # pragma: no cover - signal path
    _kill_child()
    os._exit(0)


def _child_main(worker: str, request: dict[str, object]) -> None:
    """Run one job in the forked child; never returns."""

    # Give the job its own process group so a timeout can kill grandchildren
    # too, matching the cold runner's setsid + killpg semantics.
    with contextlib.suppress(OSError):
        os.setsid()

    # The zygote's SIGTERM/SIGINT handler only makes sense in the parent; in the
    # child it would swallow a server group-kill and turn a hard stop into exit 0.
    for signum in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(OSError, ValueError):
            signal.signal(signum, signal.SIG_DFL)

    code = 1
    try:
        # The worker gets a clean, predictable I/O surface: no zygote stdin,
        # and stdout/stderr go to files the parent reads afterwards.
        os.chdir(str(request["workdir"]))
        devnull = os.open(os.devnull, os.O_RDONLY)
        os.dup2(devnull, 0)
        os.close(devnull)
        for fd, key in ((1, "stdout"), (2, "stderr")):
            target = os.open(
                str(request[key]), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            os.dup2(target, fd)
            os.close(target)
        argv = [str(part) for part in request.get("argv") or []]  # type: ignore[union-attr]
        sys.argv = [worker, *argv]
        sys.path.insert(0, os.path.dirname(worker))
        import runpy

        runpy.run_path(worker, run_name="__main__")
        code = 0
    except SystemExit as exc:
        payload = exc.code
        code = int(payload) if isinstance(payload, int) else (0 if payload is None else 1)
    except BaseException:  # noqa: BLE001 - the zygote must never die with the child
        traceback.print_exc()
        code = 1
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:  # noqa: BLE001 - a closed pipe must not mask the code
            pass
        os._exit(code)


def _run(request: dict[str, object]) -> dict[str, object]:
    """Fork one child for ``request`` and report its outcome to the parent."""

    global _CURRENT_PID
    worker = str(request["worker"])
    timeout_s = float(request["timeout_s"])
    started = time.monotonic()
    pid = os.fork()
    if pid == 0:  # pragma: no cover - child
        _child_main(worker, request)
    _CURRENT_PID = pid
    deadline = started + timeout_s
    timed_out = False
    exit_code: int | None = None
    try:
        while True:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done == pid:
                if os.WIFEXITED(status):
                    exit_code = os.WEXITSTATUS(status)
                elif os.WIFSIGNALED(status):
                    exit_code = -os.WTERMSIG(status)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                _kill_tree(pid)
                with contextlib.suppress(OSError):
                    os.waitpid(pid, 0)
                break
            time.sleep(0.004)
    finally:
        _CURRENT_PID = None
    return {
        "type": "done",
        "id": request.get("id"),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_s": round(time.monotonic() - started, 4),
    }


def _read_request(timeout_s: float) -> dict[str, object] | None:
    """Read one JSON line from stdin; ``None`` on EOF or idle timeout."""

    ready, _, _ = select.select([sys.stdin], [], [], timeout_s)
    if not ready:
        return None
    line = sys.stdin.readline()
    if not line:
        return None
    try:
        payload = json.loads(line)
    except ValueError:
        _reply({"type": "error", "error": "invalid request line"})
        return {}
    return payload if isinstance(payload, dict) else {}


def _preload() -> tuple[bool, str]:
    """Import the CAD stack now; the child then only pays for user geometry."""

    try:
        import build123d
    except Exception as exc:  # noqa: BLE001 - reported to the parent as a fallback
        return False, f"{type(exc).__name__}: {exc}"
    version = str(getattr(build123d, "__version__", "unknown"))
    return True, version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="print3d-warm-worker")
    parser.add_argument("--worker", required=True, help="worker script to fork for each job")
    parser.add_argument("--idle-seconds", type=float, default=600.0)
    args = parser.parse_args(argv)

    ok, detail = _preload()
    if not ok:
        _reply({"type": "ready", "ok": False, "error": detail})
        return 2

    for signum in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(OSError, ValueError):  # non-main thread
            signal.signal(signum, _on_signal)
    _reply(
        {
            "type": "ready",
            "ok": True,
            "pid": os.getpid(),
            "python": sys.version.split()[0],
            "build123d": detail,
        }
    )

    while True:
        request = _read_request(args.idle_seconds)
        if request is None:
            return 0
        kind = request.get("type")
        if kind == "shutdown":
            return 0
        if kind == "run":
            _reply(_run(request))
            continue
        _reply({"type": "error", "id": request.get("id"), "error": f"unknown request {kind!r}"})


if __name__ == "__main__":
    raise SystemExit(main())
