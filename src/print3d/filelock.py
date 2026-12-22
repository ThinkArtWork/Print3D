"""Cross-process advisory locking for small JSON state files.

Used for config read-modify-write sections and per-job execution leases.
The lock file lives next to the state file; the OS releases it on process exit.
"""

from __future__ import annotations

import errno
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_CONTENDED = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}
_CONTENDED_WINERROR = {32, 33}  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
_OPEN_ATTEMPTS = 20
_OPEN_BACKOFF_S = 0.002


def acquire(path: str | Path, *, blocking: bool = True) -> int | None:
    """Acquire an advisory lock and return its descriptor.

    Non-blocking acquisition returns ``None`` when another process owns it.
    The descriptor must be passed to :func:`release`.
    """

    lock_path = Path(str(path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd: int | None = None
    for attempt in range(_OPEN_ATTEMPTS):
        try:
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            break
        except PermissionError:
            # Windows: several processes racing to create the same fresh lock
            # file with O_CREAT|O_RDWR can transiently get EACCES (winerror is
            # None).  Back off and retry; only give up on the last attempt.
            if os.name != "nt" or attempt == _OPEN_ATTEMPTS - 1:
                raise
            time.sleep(_OPEN_BACKOFF_S * (attempt + 1))
    if fd is None:  # pragma: no cover - the loop either returns or raises
        raise OSError(f"Could not open lock file for {path}")
    try:
        if os.name == "nt":
            import msvcrt

            # msvcrt.locking accepts a range beyond EOF.  Never initialise the
            # file with a write here: another process may already hold the
            # lock on that first byte, and the write would fail with EACCES.
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            operation = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
            fcntl.flock(fd, operation)
    except OSError as exc:
        os.close(fd)
        contended = exc.errno in _CONTENDED or getattr(exc, "winerror", None) in _CONTENDED_WINERROR
        if blocking or not contended:
            raise
        return None
    return fd


def release(fd: int) -> None:
    """Release a descriptor returned by :func:`acquire`."""

    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def exclusive(path: str | Path) -> Iterator[None]:
    """Hold an exclusive advisory lock for a small JSON state file."""

    fd = acquire(path)
    if fd is None:  # pragma: no cover - the blocking branch cannot return None
        raise OSError(f"Could not acquire lock for {path}")
    try:
        yield
    finally:
        release(fd)
