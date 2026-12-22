"""Per-printer send locks and idempotency markers.

A ``send`` call has two phases: a synchronous preflight (load the slice, check
the printer state, submit the job) and an asynchronous upload/start inside the
job runner.  Without a lock, two concurrent calls can both see an idle printer
and both start a print.  The lock file makes the check-then-submit sequence
atomic across threads and processes; the marker makes a retried request return
the original job instead of printing twice.

Both live under ``<workspace>/cache`` and are safe to delete after a crash.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from .errors import InvalidArgument
from .workspace import Workspace, atomic_write_text

LOCK_TTL_S = 30 * 60
"""A lock older than this is considered abandoned (the upload/start job is short)."""


def _cache_dir(workspace: Workspace, name: str) -> Path:
    directory = workspace.root / "cache" / name
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def lock_path(workspace: Workspace, printer_id: str) -> Path:
    return _cache_dir(workspace, "locks") / f"send-{printer_id}.lock"


def read_lock(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def acquire(
    workspace: Workspace,
    printer_id: str,
    *,
    job_id: str = "",
    ttl_s: float = LOCK_TTL_S,
) -> tuple[Path, str]:
    """Take the send lock or raise a tool-safe ``InvalidArgument``.

    Returns ``(path, token)``; pass both to :func:`release`.  The token prevents
    a late release from deleting a newer lock after a crash/restart.
    """

    path = lock_path(workspace, printer_id)
    token = secrets.token_hex(8)
    payload = json.dumps(
        {
            "printer_id": printer_id,
            "job_id": job_id,
            "token": token,
            "pid": os.getpid(),
            "created_at": time.time(),
        },
        ensure_ascii=False,
    )
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            holder = read_lock(path) or {}
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                age = 0.0
            if age > ttl_s:
                path.unlink(missing_ok=True)
                continue
            raise InvalidArgument(
                f"another send to printer {printer_id!r} is already in progress",
                hint=(
                    "Wait for that job to finish (poll job_status with view=\"summary\"), then retry. "
                    "If no send is running, the lock is stale; it expires automatically."
                ),
                details={
                    "printer_id": printer_id,
                    "held_by_job": holder.get("job_id") or None,
                    "age_s": round(age, 1),
                },
            ) from None
        else:
            os.write(fd, payload.encode("utf-8"))
            os.close(fd)
            return path, token
    raise InvalidArgument(
        f"could not acquire the send lock for printer {printer_id!r}",
        hint="Delete the stale lock under <workspace>/cache/locks and retry.",
    )


def release(path: Path, token: str) -> None:
    """Release ``path`` only if this caller still owns it."""

    holder = read_lock(path) or {}
    if holder.get("token") != token:
        return
    path.unlink(missing_ok=True)


def send_key(
    printer_id: str,
    slice_id: str,
    gcode_sha256: str,
    *,
    start: bool,
    flow_calibrate: bool,
) -> str:
    """Stable idempotency key for one logical send request."""

    import hashlib

    raw = "\0".join(
        [
            printer_id,
            slice_id,
            gcode_sha256,
            "start=1" if start else "start=0",
            "flow=1" if flow_calibrate else "flow=0",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def marker_path(workspace: Workspace, key: str) -> Path:
    return _cache_dir(workspace, "send-keys") / f"{key}.json"


def read_marker(workspace: Workspace, key: str) -> dict[str, Any] | None:
    return read_lock(marker_path(workspace, key))


def write_marker(
    workspace: Workspace,
    key: str,
    *,
    job_id: str,
    printer_id: str,
    slice_id: str,
    gcode_sha256: str,
) -> None:
    atomic_write_text(
        marker_path(workspace, key),
        json.dumps(
            {
                "key": key,
                "job_id": job_id,
                "printer_id": printer_id,
                "slice_id": slice_id,
                "gcode_sha256": gcode_sha256,
                "created_at": time.time(),
            },
            ensure_ascii=False,
        )
        + "\n",
        mode=0o600,
    )


def clear_marker(workspace: Workspace, key: str) -> None:
    marker_path(workspace, key).unlink(missing_ok=True)


__all__ = [
    "LOCK_TTL_S",
    "acquire",
    "clear_marker",
    "lock_path",
    "marker_path",
    "read_lock",
    "read_marker",
    "release",
    "send_key",
    "write_marker",
]
