"""Keep one preloaded CAD zygote per interpreter and route worker runs through it.

A cold :func:`print3d.cad.run_script` starts a new interpreter and imports
build123d/OCP before the model is even read: ~1.9 s of the ~2 s call.  This
module starts :mod:`print3d.warm_worker` once, waits for its ready handshake and
then asks it to ``fork()`` one child per run.  The child is a normal worker
process — same rlimits, same working directory, same scrubbed environment, same
files — so the security model does not change; only the repeated import
disappears (measured: 2.0 s cold -> ~0.15 s warm).

Design constraints:

* **Pure optimisation.**  :meth:`WarmPool.run` returns ``None`` whenever the
  pool cannot be used (Windows has no ``fork``, the CAD interpreter cannot
  import build123d, the pool died, the protocol timed out).  The caller then
  falls back to :func:`print3d.processes.run_bounded` and nothing is lost.
* **One job at a time.**  Requests are serialised by a lock.  A build takes
  fractions of a second; forking many CAD children in parallel would multiply
  OCCT memory (hundreds of MB each) for no throughput gain on this workload.
* **Process-wide and keyed by interpreter.**  ``config.cad.python`` can point at
  another venv, so a pool belongs to one interpreter path.  ``atexit`` closes
  them.
* **No secrets.**  The zygote is started with :func:`print3d.cad.clean_env`, so
  user code cannot read the server's environment even transitively.
"""

from __future__ import annotations

import atexit
import json
import os
import select
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import processes
from .processes import clean_env

__all__ = [
    "WarmPool",
    "WarmHandshake",
    "run_warm",
    "prefetch",
    "close_all",
    "warm_enabled",
]

WARM_WORKER = Path(__file__).with_name("warm_worker.py")

#: How long the zygote may take to import build123d and answer the handshake.
START_TIMEOUT_S = 90.0

#: Extra patience on top of the job's own timeout before the parent gives up on
#: the protocol (the zygote enforces the real deadline itself).
_PROTOCOL_GRACE_S = 30.0

#: Default idle lifetime of a zygote; the next run restarts it transparently.
IDLE_SECONDS = 600.0


class WarmHandshake:
    """First line the zygote writes: readiness plus the imported stack version."""

    __slots__ = ("ok", "error", "version", "python")

    def __init__(self, payload: dict[str, Any]) -> None:
        self.ok = bool(payload.get("ok"))
        self.error = str(payload.get("error") or "")
        self.version = str(payload.get("build123d") or "")
        self.python = str(payload.get("python") or "")


def warm_enabled() -> bool:
    """Warm execution is a POSIX-only optimisation; ``PRINT3D_NO_WARM_POOL=1`` disables it."""
    if os.name == "nt" or not hasattr(os, "fork"):
        return False
    return os.environ.get("PRINT3D_NO_WARM_POOL", "").strip() not in {"1", "true", "yes"}


def _read_line(fd: int, deadline: float) -> str | None:
    """Read one UTF-8 line from ``fd`` before ``deadline``; ``None`` on timeout/EOF."""

    buffer = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            return None
        try:
            chunk = os.read(fd, 1)
        except OSError:
            return None
        if not chunk:
            return None
        if chunk == b"\n":
            return buffer.decode("utf-8", "replace")
        buffer += chunk


class WarmPool:
    """One preloaded zygote for one CAD interpreter."""

    def __init__(self, python: str, worker: Path, *, idle_seconds: float = IDLE_SECONDS) -> None:
        self.python = python
        self.worker = Path(worker)
        self.idle_seconds = idle_seconds
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._broken = False
        self._handshake: WarmHandshake | None = None

    # -- lifecycle -------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _start(self) -> bool:
        """Start the zygote and consume its handshake; ``False`` means fall back."""

        if self._broken:
            return False
        command = [
            self.python,
            "-I",
            "-B",
            str(WARM_WORKER),
            "--worker",
            str(self.worker),
            "--idle-seconds",
            str(int(self.idle_seconds)),
        ]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=clean_env(),
                start_new_session=True,
            )
        except OSError:
            self._broken = True
            return False
        self._process = process
        stdout = process.stdout
        if stdout is None:  # pragma: no cover - defensive
            self._kill()
            return False
        line = _read_line(stdout.fileno(), time.monotonic() + START_TIMEOUT_S)
        if line is None:
            self._kill()
            self._broken = True
            return False
        try:
            payload = json.loads(line)
        except ValueError:
            payload = {"ok": False, "error": "invalid handshake"}
        handshake = WarmHandshake(payload if isinstance(payload, dict) else {})
        self._handshake = handshake
        if not handshake.ok:
            # A missing CAD stack is a permanent property of this interpreter;
            # retrying would pay the import failure on every build.
            self._broken = True
            self._kill()
            return False
        return True

    def _kill(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        if process.poll() is None:
            processes.terminate_tree(process)
        for stream in (process.stdin, process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass

    def _ensure(self) -> bool:
        if self.running:
            return True
        return self._start()

    def close(self) -> None:
        """Ask the zygote to exit, then kill it if it does not comply."""

        with self._lock:
            process = self._process
            if process is None:
                return
            self._process = None
            if process.poll() is None and process.stdin is not None:
                try:
                    process.stdin.write('{"type": "shutdown"}\n')
                    process.stdin.flush()
                except (OSError, ValueError):
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                processes.terminate_tree(process)
            for stream in (process.stdin, process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass

    # -- protocol --------------------------------------------------------

    def _send(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """Send one request and read its reply; ``None`` on any protocol failure."""

        process = self._process
        if process is None or process.stdin is None or process.stdout is None:
            return None
        started = time.monotonic()
        try:
            process.stdin.write(json.dumps(request, separators=(",", ":")) + "\n")
            process.stdin.flush()
        except (OSError, ValueError):
            self._kill()
            return None
        timeout_s = float(request["timeout_s"])
        line = _read_line(
            process.stdout.fileno(), started + timeout_s + _PROTOCOL_GRACE_S
        )
        if line is None:
            # The zygote enforces deadlines itself; silence here means the pool
            # (or the pipe) is broken, so the caller must cold-run the job.
            self._kill()
            return None
        try:
            reply = json.loads(line)
        except ValueError:
            self._kill()
            return None
        if not isinstance(reply, dict) or reply.get("type") != "done":
            self._kill()
            return None
        if reply.get("id") != request.get("id"):
            self._kill()
            return None
        return reply

    def run(
        self,
        command: list[str],
        *,
        cwd: Path,
        timeout: float,
    ) -> processes.Bounded | None:
        """Run one worker command in a forked child; ``None`` means "run cold".

        ``command`` is the same argv the cold path would use, so callers build it
        once and only the execution path changes.
        """

        if not warm_enabled() or len(command) < 5:
            return None
        worker = Path(command[3])
        argv = command[4:]
        with self._lock:
            try:
                if not self._ensure():
                    return None
            except (OSError, ValueError, TypeError):
                return None
            directory: Path | None = None
            try:
                directory = Path(tempfile.mkdtemp(prefix="print3d-warm-"))
                stdout_path = directory / "stdout.log"
                stderr_path = directory / "stderr.log"
                self._next_id += 1
                request = {
                    "id": self._next_id,
                    "type": "run",
                    "worker": str(worker),
                    "argv": argv,
                    "workdir": str(cwd),
                    "timeout_s": float(timeout),
                    "stdout": str(stdout_path),
                    "stderr": str(stderr_path),
                }
                reply = self._send(request)
                if reply is None:
                    return None
                stdout = _tail_file(stdout_path)
                stderr = _tail_file(stderr_path)
                timed_out = bool(reply.get("timed_out"))
                exit_code = reply.get("exit_code")
                return processes.Bounded(
                    stdout=stdout,
                    stderr=stderr,
                    exit_code=exit_code if isinstance(exit_code, int) else None,
                    duration_s=float(reply.get("duration_s") or 0.0),
                    timed_out=timed_out,
                )
            except (OSError, ValueError, TypeError):
                # The warm path is an optimisation; any setup failure must
                # fall back to the cold runner instead of failing the build.
                return None
            finally:
                if directory is not None:
                    shutil.rmtree(directory, ignore_errors=True)


def _tail_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


_POOLS: dict[tuple[str, str], WarmPool] = {}
_POOLS_LOCK = threading.Lock()


def _pool_for(python: str, worker: Path) -> WarmPool:
    key = (str(python), str(worker))
    with _POOLS_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            pool = WarmPool(str(python), worker)
            _POOLS[key] = pool
        return pool


def run_warm(
    command: list[str],
    *,
    cwd: Path,
    timeout: float,
    python: str,
) -> processes.Bounded | None:
    """Try the warm path for ``command``; ``None`` when the caller should run cold."""

    worker = Path(command[3]) if len(command) > 3 else Path()
    if not worker.is_file():
        return None
    return _pool_for(python, worker).run(command, cwd=cwd, timeout=timeout)


def prefetch(python: str, worker: Path) -> None:
    """Start a zygote in a daemon thread so the first real build is not cold.

    Best-effort by design: a prefetch failure must never surface to a user, and
    the pool stays lazy whenever the platform cannot use it.
    """

    if not warm_enabled():
        return
    pool = _pool_for(str(python), Path(worker))

    def _start() -> None:
        try:
            with pool._lock:
                pool._ensure()
        except BaseException:  # noqa: BLE001 - a background warmup is never fatal
            pass

    threading.Thread(target=_start, name="print3d-warm-prefetch", daemon=True).start()


def close_all() -> None:
    """Close every pool in this process (tests and interpreter shutdown)."""

    with _POOLS_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        pool.close()


atexit.register(close_all)
