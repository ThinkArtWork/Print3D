"""One cached snapshot of the expensive local capability probes.

``capabilities``, ``route`` and ``doctor`` used to call ``probe_cad`` /
``probe_render`` / ``probe_engines`` independently: the CAD probe could run
twice per request, and a replaced Blender could be reported as two different
versions by two entry points.  This module computes the answer once and lets
every entry point read the same snapshot.

The snapshot is keyed by the identity of everything the probes depend on
(config file, interpreter, engine executables, Blender executable).  Cloud
provider readiness is deliberately *not* cached: a key can appear in the
environment at any moment.  ``reset_capability_caches()`` drops the snapshot,
and ``route(refresh=True)`` forces one re-probe.
"""

from __future__ import annotations

import copy
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from . import capabilities as caps
from .config import LoadedConfig
from .registry import Registry


@dataclass(frozen=True)
class ProbeSnapshot:
    """Result of the local probes: CAD, Blender render and every engine."""

    cad: dict[str, Any]
    render: dict[str, Any]
    engines: list[dict[str, Any]]

    @property
    def readiness(self) -> dict[str, bool]:
        return {
            "cad": bool(self.cad.get("available")),
            "blender": bool(self.render.get("available")),
        }


_probe_cache: OrderedDict[tuple[Any, ...], tuple[float, ProbeSnapshot]] = OrderedDict()


def clear_probe_cache() -> None:
    """Drop the cached snapshot; the next call re-probes the environment."""

    with caps._cache_lock:
        _probe_cache.clear()


def probe_snapshot(
    loaded: LoadedConfig,
    registry: Registry,
    *,
    refresh: bool = False,
) -> ProbeSnapshot:
    """Return the cached local probe snapshot, computing it once on a miss."""

    if refresh:
        caps.reset_capability_caches()
    key = caps._config_identity(loaded)
    if key is not None:
        cached = caps._cache_get(_probe_cache, key)
        if cached is not caps._CACHE_MISS:
            return copy.deepcopy(cached)

    # A cache miss may be caused by a replaced Blender: drop the version memo
    # before probing, otherwise the stale subprocess result wins.
    configured = loaded.config.render.blender_path
    if caps._note_blender_executable(configured):
        caps._clear_blender_version_cache()

    cad = caps.probe_cad(loaded)
    render = caps.probe_render(loaded)
    engines = caps.probe_engines(loaded, registry, cad_probe=cad)
    snapshot = ProbeSnapshot(cad=cad, render=render, engines=engines)
    if key is not None:
        caps._cache_put(_probe_cache, key, snapshot, caps._READINESS_TTL_S)
    return copy.deepcopy(snapshot)


__all__ = ["ProbeSnapshot", "clear_probe_cache", "probe_snapshot"]
