"""Job storage and the job state machine.

Layout: ``<workspace>/jobs/<job_id>/job.json`` (mode 0600, written atomically).

    queued ──▶ running ──▶ succeeded
       │           ├────▶ failed
       └───────────┴────▶ cancelled

Every long-running operation (cloud generation, slicing, rendering) is
asynchronous: submit returns a job id, hosts poll ``job_status``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ._infra import write_json
from .errors import InvalidArgument, JobNotFound, JobStateError
from .filelock import acquire, exclusive, release
from .numbers import is_finite_number
from .workspace import Workspace

JOB_ID_RE = re.compile(r"^j_[A-Za-z0-9_]{4,64}$")
JOB_FILE = "job.json"

_READ_ATTEMPTS = 6
_READ_BACKOFF_S = 0.02

_log = logging.getLogger(__name__)


def _read_job_text(path: Path) -> str:
    """Read a job record, retrying a transient Windows sharing violation.

    Writers replace ``job.json`` atomically.  On Windows a reader can briefly
    see ``PermissionError`` while the replace is in flight; retry that here
    rather than reporting a corrupt record.  (The writer's ``os.replace`` has
    its own retry in ``workspace._replace``.)
    """

    for attempt in range(_READ_ATTEMPTS):
        try:
            return path.read_text(encoding="utf-8-sig")
        except PermissionError:
            if attempt + 1 == _READ_ATTEMPTS:
                raise
            time.sleep(_READ_BACKOFF_S * (attempt + 1))
    raise AssertionError("unreachable")  # pragma: no cover


STATES: tuple[str, ...] = ("queued", "running", "succeeded", "failed", "cancelled")
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "failed", "cancelled"}),
    "running": frozenset({"succeeded", "failed", "cancelled"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_job_id(now: datetime | None = None) -> str:
    """Time-sortable, path-safe job id: ``j_20261113T222000Z_1a2b3c4d``."""
    moment = now or utcnow()
    stamp = moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"j_{stamp}_{secrets.token_hex(4)}"


def validate_job_id(job_id: str) -> str:
    if not isinstance(job_id, str) or not JOB_ID_RE.match(job_id):
        raise InvalidArgument(
            f"Invalid job id: {job_id!r}",
            hint="Job ids look like `j_20261113T222000Z_1a2b3c4d`.",
        )
    return job_id


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).isoformat() if moment else None


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass
class Artifact:
    path: str
    kind: str | None = None
    bytes: int | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"path": self.path}
        if self.kind:
            data["kind"] = self.kind
        if self.bytes is not None:
            data["bytes"] = self.bytes
        if self.sha256:
            data["sha256"] = self.sha256
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Artifact:
        return cls(
            path=str(data.get("path", "")),
            kind=data.get("kind"),
            bytes=data.get("bytes"),
            sha256=data.get("sha256"),
        )


@dataclass
class Job:
    id: str
    kind: str
    state: str = "queued"
    provider: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    progress: float | None = None
    message: str | None = None
    error: dict[str, Any] | None = None
    artifacts: list[Artifact] = field(default_factory=list)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def duration_seconds(self) -> float | None:
        if not self.started_at:
            return None
        end = self.finished_at or utcnow()
        return round((end - self.started_at).total_seconds(), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "kind": self.kind,
            "state": self.state,
            "provider": self.provider,
            "params": self.params,
            "result": self.result,
            "progress": self.progress,
            "message": self.message,
            "error": self.error,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "duration_seconds": self.duration_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Job:
        state = _validate_job_record(data)
        try:
            return cls(
                id=data["job_id"],
                kind=data["kind"],
                state=state,
                provider=data.get("provider"),
                params=dict(data.get("params") or {}),
                result=dict(data.get("result") or {}),
                progress=data.get("progress"),
                message=data.get("message"),
                error=data.get("error"),
                artifacts=[Artifact.from_dict(item) for item in data.get("artifacts") or []],
                created_at=_job_timestamp(data.get("created_at"), "created_at") or utcnow(),
                updated_at=_job_timestamp(data.get("updated_at"), "updated_at") or utcnow(),
                started_at=_job_timestamp(data.get("started_at"), "started_at"),
                finished_at=_job_timestamp(data.get("finished_at"), "finished_at"),
            )
        except JobStateError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise _invalid_job_record(str(exc)) from exc


def _check_progress(progress: float | None) -> float | None:
    if progress is None:
        return None
    if not isinstance(progress, (int, float)) or isinstance(progress, bool):
        raise InvalidArgument(f"progress must be a number in [0, 1], got {progress!r}")
    if not is_finite_number(progress):
        raise InvalidArgument(f"progress must be a finite number in [0, 1], got {progress!r}")
    if progress < 0 or progress > 1:
        raise InvalidArgument(f"progress must be in [0, 1], got {progress!r}")
    return float(progress)


def _invalid_job_record(detail: str) -> JobStateError:
    return JobStateError(
        f"Corrupt job record: {detail}",
        hint="Delete the job directory if it is not needed.",
    )


def _job_timestamp(value: Any, field: str) -> datetime | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise _invalid_job_record(f"{field} must be an ISO timestamp or null")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise _invalid_job_record(f"{field} is not a valid ISO timestamp: {value!r}") from exc


def _validate_job_record(data: Any) -> str:
    """Validate one ``job.json`` payload and return its state.

    Malformed records raise :class:`JobStateError` instead of ``KeyError`` /
    ``TypeError`` so every caller (``load``, ``iter_jobs`` / ``list``, startup
    recovery and ``counts``) treats them the same way: skip the record and keep
    serving the rest of the jobs.
    """

    if not isinstance(data, dict):
        raise _invalid_job_record("expected a JSON object")
    for name in ("job_id", "kind"):
        value = data.get(name)
        if not isinstance(value, str) or not value.strip():
            raise _invalid_job_record(f"{name} must be a non-empty string")
    state = data.get("state", "queued")
    if state is None:
        state = "queued"
    if not isinstance(state, str) or not state.strip():
        raise _invalid_job_record("state must be a non-empty string")
    provider = data.get("provider")
    if provider is not None and not isinstance(provider, str):
        raise _invalid_job_record("provider must be a string or null")
    for name in ("params", "result", "error"):
        value = data.get(name)
        if value is not None and not isinstance(value, dict):
            raise _invalid_job_record(f"{name} must be a JSON object or null")
    message = data.get("message")
    if message is not None and not isinstance(message, str):
        raise _invalid_job_record("message must be a string or null")
    try:
        _check_progress(data.get("progress"))
    except InvalidArgument as exc:
        raise _invalid_job_record(f"progress is invalid: {exc.message}") from exc
    artifacts = data.get("artifacts")
    if artifacts is not None:
        if not isinstance(artifacts, list):
            raise _invalid_job_record("artifacts must be a list")
        for index, item in enumerate(artifacts):
            if not isinstance(item, dict):
                raise _invalid_job_record(f"artifacts[{index}] must be an object")
            path = item.get("path")
            if not isinstance(path, str) or not path.strip():
                raise _invalid_job_record(
                    f"artifacts[{index}].path must be a non-empty string"
                )
            kind = item.get("kind")
            if kind is not None and not isinstance(kind, str):
                raise _invalid_job_record(
                    f"artifacts[{index}].kind must be a string or null"
                )
            size = item.get("bytes")
            if size is not None and (
                not isinstance(size, int) or isinstance(size, bool) or size < 0
            ):
                raise _invalid_job_record(
                    f"artifacts[{index}].bytes must be a non-negative integer or null"
                )
            digest = item.get("sha256")
            if digest is not None and not isinstance(digest, str):
                raise _invalid_job_record(
                    f"artifacts[{index}].sha256 must be a string or null"
                )
    return state


def sha256_file(path: Path, *, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def _read_job_state(path: Path) -> str | None:
    """Read only the top-level state from one job record.

    ``counts`` uses this instead of ``Job.from_dict`` so a status/health check
    does not materialise ``Job``/``Artifact`` objects for every record; params
    and result payloads can be large and are irrelevant to a count.

    Returns ``None`` for records the full loader would skip as corrupt: JSON
    errors and records rejected by the same field validation as
    ``Job.from_dict``.  An absent ``state`` defaults to ``queued`` exactly like
    ``Job.from_dict``.
    """

    try:
        data = json.loads(_read_job_text(path))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    try:
        return _validate_job_record(data)
    except JobStateError:
        return None


class JobStore:
    """Filesystem-backed job store rooted in one workspace."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.root = workspace.jobs_dir
        self.root.mkdir(parents=True, exist_ok=True)

    # -- low level -------------------------------------------------------
    def job_dir(self, job_id: str) -> Path:
        return self.root / validate_job_id(job_id)

    def job_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / JOB_FILE

    def acquire_execution(self, job_id: str) -> int | None:
        """Claim the execution lease; ``None`` means another process owns it."""

        return acquire(self.job_dir(job_id) / "execution", blocking=False)

    def release_execution(self, descriptor: int) -> None:
        release(descriptor)

    def save(self, job: Job) -> Job:
        job.updated_at = utcnow()
        directory = self.job_dir(job.id)
        directory.mkdir(parents=True, exist_ok=True)
        write_json(directory / JOB_FILE, job.to_dict())
        return job

    def _mutate(self, job_id: str, mutate: Callable[[Job], None]) -> Job:
        """Apply one read-modify-write transaction under the per-job JSON lock."""
        # Fail before taking the lock: exclusive() creates the lock's parent dir,
        # which would otherwise leave a stray directory for an unknown job.
        self.load(job_id)
        with exclusive(self.job_path(job_id)):
            job = self.load(job_id)
            mutate(job)
            return self.save(job)

    def load(self, job_id: str) -> Job:
        path = self.job_path(job_id)
        if not path.is_file():
            raise JobNotFound(
                f"Job not found: {job_id}",
                hint="List jobs with `print3d jobs`, or check the id returned at submit time.",
                details={"job_id": job_id},
            )
        try:
            data = json.loads(_read_job_text(path))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise JobStateError(
                f"Corrupt job record: {path}",
                hint="Delete the job directory if it is not needed.",
                details={"path": str(path), "error": str(exc)},
            ) from exc
        try:
            return Job.from_dict(data)
        except JobStateError as exc:
            raise JobStateError(
                f"Corrupt job record: {path}",
                hint="Delete the job directory if it is not needed.",
                details={"path": str(path), "error": exc.message},
            ) from exc

    def exists(self, job_id: str) -> bool:
        return self.job_path(job_id).is_file()

    def iter_jobs(self) -> Iterator[Job]:
        for entry in sorted(self.root.iterdir(), reverse=True):
            if entry.is_dir() and JOB_ID_RE.match(entry.name):
                try:
                    yield self.load(entry.name)
                except JobNotFound:
                    continue
                except JobStateError as exc:
                    _log.warning("Skipping bad job record %s: %s", entry.name, exc.message)
                    continue

    # -- lifecycle -------------------------------------------------------
    def _allocate(
        self,
        kind: str,
        *,
        params: dict[str, Any] | None = None,
        provider: str | None = None,
        state: str = "queued",
    ) -> Job:
        if state not in STATES:
            raise InvalidArgument(f"Unknown job state: {state}")
        job = Job(
            id=new_job_id(), kind=kind, state=state, params=dict(params or {}), provider=provider
        )
        if state == "running":
            job.started_at = utcnow()
        self.job_dir(job.id).mkdir(parents=True, exist_ok=True)
        return job

    def create(
        self,
        kind: str,
        *,
        params: dict[str, Any] | None = None,
        provider: str | None = None,
        state: str = "queued",
    ) -> Job:
        job = self._allocate(kind, params=params, provider=provider, state=state)
        return self.save(job)

    def create_leased(
        self,
        kind: str,
        *,
        params: dict[str, Any] | None = None,
        provider: str | None = None,
    ) -> tuple[Job, int]:
        """Create a queued job and its execution lease as one step.

        ``interrupt_stale`` only sees jobs whose ``job.json`` exists; taking the
        lease before the file makes a queued job impossible to mistake for a
        leftover one.
        """

        job = self._allocate(kind, params=params, provider=provider)
        lease = self.acquire_execution(job.id)
        if lease is None:  # pragma: no cover - a fresh job id cannot be locked
            raise JobStateError(f"Job {job.id} is already owned by another executor")
        try:
            return self.save(job), lease
        except BaseException:
            release(lease)
            raise

    def transition(
        self,
        job_id: str,
        state: str,
        *,
        message: str | None = None,
        error: dict[str, Any] | None = None,
        progress: float | None = None,
        result: dict[str, Any] | None = None,
    ) -> Job:
        if state not in STATES:
            raise InvalidArgument(f"Unknown job state: {state}")

        def mutate(job: Job) -> None:
            allowed = ALLOWED_TRANSITIONS[job.state]
            if state not in allowed:
                raise JobStateError(
                    f"Cannot move job {job_id} from {job.state} to {state}",
                    hint=(
                        f"Allowed from {job.state}: {', '.join(sorted(allowed))}"
                        if allowed
                        else f"{job.state} is terminal; create a new job instead."
                    ),
                    details={"job_id": job_id, "from": job.state, "to": state},
                )
            now = utcnow()
            job.state = state
            if state == "running" and job.started_at is None:
                job.started_at = now
            if state in TERMINAL_STATES:
                job.finished_at = now
            if state == "succeeded" and job.progress is None:
                job.progress = 1.0
            if message is not None:
                job.message = message
            if error is not None:
                job.error = error
            if progress is not None:
                job.progress = _check_progress(progress)
            if result is not None:
                job.result.update(result)

        return self._mutate(job_id, mutate)

    def succeed(
        self, job_id: str, *, message: str | None = None, result: dict[str, Any] | None = None
    ) -> Job:
        return self.transition(job_id, "succeeded", message=message, result=result, progress=1.0)

    def fail(self, job_id: str, error: dict[str, Any], *, message: str | None = None) -> Job:
        return self.transition(job_id, "failed", error=error, message=message)

    def cancel(self, job_id: str, *, reason: str | None = None) -> Job:
        return self.transition(job_id, "cancelled", message=reason or "cancelled by request")

    def force_fail(
        self,
        job_id: str,
        error: dict[str, Any],
        *,
        message: str | None = None,
    ) -> Job:
        """Last-resort terminal write when the normal failed transition failed.

        Used only by the runner after ``fail``/``transition`` raised, so a job
        cannot stay "running" forever.  It is not part of the user-facing state
        machine: an already-terminal job is returned unchanged.
        """

        def mutate(job: Job) -> None:
            if job.is_terminal:
                return
            job.state = "failed"
            job.error = error
            if message is not None:
                job.message = message
            job.finished_at = utcnow()

        return self._mutate(job_id, mutate)

    def set_progress(self, job_id: str, progress: float, *, message: str | None = None) -> Job:
        def mutate(job: Job) -> None:
            if job.is_terminal:
                raise JobStateError(
                    f"Job {job_id} already finished ({job.state})",
                    details={"job_id": job_id, "state": job.state},
                )
            job.progress = _check_progress(progress)
            if message is not None:
                job.message = message

        return self._mutate(job_id, mutate)

    def add_artifact(
        self,
        job_id: str,
        path: Path,
        *,
        kind: str | None = None,
        sha256: str | None = None,
        store_bytes: bool = True,
    ) -> Job:
        # Keep the original error precedence: an unknown job fails before the
        # artifact path is inspected.
        self.load(job_id)
        resolved = Path(path)
        artifact = Artifact(
            path=self.workspace.rel(resolved),
            kind=kind,
            bytes=resolved.stat().st_size if store_bytes and resolved.is_file() else None,
            sha256=sha256 or (sha256_file(resolved) if resolved.is_file() else None),
        )

        def mutate(job: Job) -> None:
            job.artifacts.append(artifact)

        return self._mutate(job_id, mutate)

    # -- queries ---------------------------------------------------------
    def list(
        self,
        *,
        limit: int = 50,
        kind: str | None = None,
        state: str | None = None,
    ) -> list[Job]:
        items = list(self.iter_jobs())
        if kind:
            items = [job for job in items if job.kind == kind]
        if state:
            items = [job for job in items if job.state == state]
        items.sort(key=lambda job: job.created_at, reverse=True)
        return items[: max(0, limit)]

    def counts(self) -> dict[str, int]:
        """Count jobs per state without loading full job records.

        ``system_status`` calls this on every host connect, so it only reads the
        top-level ``state`` field of each ``job.json``.  Unreadable/corrupt
        records are skipped exactly like ``iter_jobs``; structurally incomplete
        records (no ``job_id``/``kind``) are skipped as well because there is no
        meaningful state to count.  Ordering is irrelevant here, so the sorted
        directory walk from ``iter_jobs`` is skipped too.
        """

        counts = {state: 0 for state in STATES}
        for entry in self.root.iterdir():
            if not (entry.is_dir() and JOB_ID_RE.match(entry.name)):
                continue
            state = _read_job_state(entry / JOB_FILE)
            if state is None:
                continue
            counts[state] = counts.get(state, 0) + 1
        return counts

    def interrupt_stale(self) -> list[str]:
        """Close non-terminal jobs left by a previous server process.

        The work is not replayed: an upload/start may have reached the printer
        before the process exited, especially for ``print.send``.
        """

        interrupted: list[str] = []
        for job in self.iter_jobs():
            if job.state not in {"queued", "running"}:
                continue
            descriptor = self.acquire_execution(job.id)
            if descriptor is None:
                # A live runner in another process still owns this job.
                continue
            try:
                current = self.load(job.id)
                if current.state not in {"queued", "running"}:
                    continue
                message = "server restarted before the job finished; verify external side effects"
                if current.kind == "print.send":
                    message += "; check the printer before sending again"
                self.fail(
                    current.id,
                    {
                        "code": "job_interrupted",
                        "message": "Job was interrupted by a server restart",
                        "hint": (
                            "Check the printer before retrying; do not assume the upload "
                            "or print did not start."
                            if current.kind == "print.send"
                            else "Retry the operation if its output is incomplete."
                        ),
                    },
                    message=message,
                )
                interrupted.append(current.id)
            finally:
                self.release_execution(descriptor)
        return interrupted
