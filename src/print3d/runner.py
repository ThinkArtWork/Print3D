"""Background execution for long adapter calls (local generators, future cloud jobs)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import Print3DError, error_payload
from .jobs import Job, JobStore

_log = logging.getLogger(__name__)


class JobRunner:
    """A small thread pool that owns the job state transitions."""

    def __init__(self, store: JobStore, *, workers: int = 2) -> None:
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="print3d-job")
        self._lock = threading.Lock()
        self._leases: dict[str, int] = {}
        self._events: dict[str, threading.Event] = {}

    def submit(
        self,
        kind: str,
        fn: Callable[[str], dict[str, Any]],
        *,
        params: dict[str, Any] | None = None,
        provider: str | None = None,
    ) -> Job:
        job, lease = self.store.create_leased(kind, params=params, provider=provider)
        event = threading.Event()
        with self._lock:
            self._leases[job.id] = lease
            self._events[job.id] = event
        try:
            future = self._pool.submit(self._execute, job.id, fn)
            future.add_done_callback(
                lambda done: self._release_lease(job.id) if done.cancelled() else None
            )
        except BaseException:
            self._release_lease(job.id)
            raise
        return job

    def event(self, job_id: str) -> threading.Event | None:
        """The cancellation event a running job's worker can observe."""

        with self._lock:
            return self._events.get(job_id)

    def cancel(self, job_id: str) -> bool:
        """Ask a queued/running job to stop; the worker reports the final state."""

        event = self.event(job_id)
        if event is None:
            return False
        job = self.store.load(job_id)
        if job.is_terminal:
            return False
        event.set()
        return True

    def _release_lease(self, job_id: str) -> None:
        with self._lock:
            lease = self._leases.pop(job_id, None)
            self._events.pop(job_id, None)
        if lease is not None:
            self.store.release_execution(lease)

    def _execute(self, job_id: str, fn: Callable[[str], dict[str, Any]]) -> None:
        try:
            self._run_with_lease(job_id, fn)
        finally:
            self._release_lease(job_id)

    def _run_with_lease(self, job_id: str, fn: Callable[[str], dict[str, Any]]) -> None:
        try:
            self.store.transition(job_id, "running")
        except Exception as exc:
            # A job that never leaves "queued" makes every job_status poll wait
            # forever.  Mark it failed instead of swallowing the transition.
            self._fail(
                job_id,
                Print3DError(
                    f"job could not start: {exc}",
                    hint="The job record could not be updated; retry the operation.",
                ),
            )
            return
        try:
            result = fn(job_id) or {}
        except Print3DError as exc:
            event = self.event(job_id)
            if event is not None and event.is_set():
                self._cancel(job_id)
            else:
                self._fail(job_id, exc)
        except BaseException as exc:  # noqa: BLE001 - a crashing job must not kill the pool
            self._fail(
                job_id,
                Print3DError(
                    f"{type(exc).__name__}: {exc}",
                    hint="This is a bug in Print3D or in the provider command.",
                ),
            )
        else:
            event = self.event(job_id)
            if event is not None and event.is_set():
                self._cancel(job_id)
            else:
                try:
                    payload = dict(result)
                except Exception as exc:
                    self._fail(
                        job_id,
                        Print3DError(
                            f"job returned an invalid result: {exc}",
                            hint="This is a bug in Print3D or in the provider command.",
                        ),
                    )
                    return
                try:
                    self.store.succeed(job_id, result=payload)
                except Exception as exc:
                    # Swallowing this leaves the job "running" forever. Record
                    # the failure instead; _fail falls back to a forced terminal
                    # state if even the failed transition cannot be written.
                    _log.exception("could not record success for job %s", job_id)
                    self._fail(
                        job_id,
                        Print3DError(
                            f"job finished but its result could not be saved: {exc}",
                            hint="The job outcome could not be recorded; retry the operation.",
                            details={"write_error": f"{type(exc).__name__}: {exc}"},
                        ),
                    )

    def _cancel(self, job_id: str) -> None:
        try:
            self.store.cancel(job_id, reason="cancelled by request")
        except Exception as exc:
            _log.exception("could not record cancellation for job %s", job_id)
            self._fail(
                job_id,
                Print3DError(
                    f"job was cancelled but the cancellation could not be saved: {exc}",
                    hint="The job outcome could not be recorded; retry the operation.",
                    details={"write_error": f"{type(exc).__name__}: {exc}"},
                ),
            )

    def _fail(self, job_id: str, exc: Print3DError) -> None:
        error = error_payload(exc)
        try:
            self.store.fail(job_id, error, message=exc.message)
            return
        except Exception:
            _log.exception("could not record failure for job %s", job_id)
        # The normal failed transition did not persist (for example the record
        # was left in an unexpected state). Force a terminal failed state so
        # pollers do not wait forever; a real disk failure still cannot be
        # repaired here, so log it and leave the error visible.
        try:
            self.store.force_fail(job_id, error, message=exc.message)
        except Exception:
            _log.exception("could not force terminal failed state for job %s", job_id)

    def wait(self, job_id: str, *, timeout_s: float = 60.0, interval: float = 0.05) -> Job | None:
        """Block until the job is terminal (tests and CLI convenience)."""

        import time

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            job = self.store.load(job_id)
            if job.is_terminal:
                return job
            time.sleep(interval)
        return self.store.load(job_id)

    def shutdown(self, *, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait, cancel_futures=True)
