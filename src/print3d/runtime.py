"""Process-wide runtime state and the unified tool error envelope."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from .assets import AssetStore
from .config import (
    LoadedConfig,
    Secrets,
    load_all,
)
from .errors import (
    Print3DError,
    error_payload,
)
from .jobs import Job, JobStore
from .registry import Registry, builtin_registry
from .runner import JobRunner
from .workspace import Workspace


@dataclass
class Runtime:
    """Everything a tool handler needs, resolved once per process."""

    workspace: Workspace
    loaded: LoadedConfig
    secrets: Secrets
    store: JobStore
    registry: Registry
    runner: JobRunner | None = None
    startup_recovery: dict[str, Any] | None = None
    #: Resolved by ``build_server``; ``route`` reports a tool as runnable only if
    #: its registrar was actually installed at this tier.
    tier: str = "all"

    @classmethod
    def create(
        cls,
        *,
        workspace: Workspace | None = None,
        config_path: str | os.PathLike[str] | None = None,
        registry: Registry | None = None,
        recover_jobs: bool = False,
    ) -> Runtime:
        ws = workspace or Workspace()
        loaded, secrets = load_all(path=config_path, workspace=ws.root)
        store = JobStore(ws)
        recovery: dict[str, Any] | None = None
        if recover_jobs:
            # Only a server owns the runner that should close leftovers from a
            # previous process; read-only CLI commands must not write job state.
            interrupted = store.interrupt_stale()
            assets = AssetStore(ws)
            generated = assets.recover_generated_revisions()
            recovery = {
                "interrupted_jobs": interrupted,
                "generated_revisions": generated,
            }
        return cls(
            workspace=ws,
            loaded=loaded,
            secrets=secrets,
            store=store,
            registry=registry or builtin_registry(loaded),
            runner=JobRunner(store),
            startup_recovery=recovery,
        )


def tool_error(exc: BaseException) -> dict[str, Any]:
    """Convert an exception into the unified error envelope."""

    if isinstance(exc, Print3DError):
        return {"ok": False, "writes_performed": False, "error": error_payload(exc)}
    return {
        "ok": False,
        "writes_performed": False,
        "error": error_payload(
            Print3DError(str(exc) or exc.__class__.__name__, code="internal_error")
        ),
    }


def job_payload(job: Job) -> dict[str, Any]:
    data = job.to_dict()
    # Keep the contract stable: durations are computed, not stored.
    data["duration_seconds"] = job.duration_seconds
    return data
