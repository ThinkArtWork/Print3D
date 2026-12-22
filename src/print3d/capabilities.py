"""Capability discovery.

``capabilities`` tells an agent what this machine can actually do — it must
never claim an adapter works when the tool is missing.  Each unavailable entry
carries a ``reason`` and a ``hint``, so the agent can tell the user what to
install instead of guessing.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import __version__, processes
from .cloud import multiview_slots
from .config import LoadedConfig, Secrets
from .engines import DEFAULT_ENGINE
from .jobs import JobStore
from .registry import Registry
from .slicers import normalise_slicer
from .workspace import Workspace


def _exists(raw: str | None) -> bool:
    if not raw:
        return False
    return Path(raw).expanduser().exists()


# -- short-lived probe caches ------------------------------------------------
#
# `route` asks the same three questions on every call while the underlying
# probes can be slow: a subprocess into a configured CAD interpreter, or a
# `blender --version` run.  The caches below are deliberately small, in-process
# and time limited — a long-running server must still notice an upgraded
# Blender or a freshly installed build123d without a restart.
#
# Cache keys are built from the on-disk identity of what was probed (config
# file mtime/size, interpreter stat, Blender executable stat), so replacing a
# file bypasses the cache even before the TTL expires.  A LoadedConfig without
# a path has no stable identity to invalidate against, so nothing is cached in
# that case.  `refresh=True` / `reset_capability_caches()` force a re-probe.
_READINESS_TTL_S = 60.0
_CAD_VERSION_TTL_S = 300.0
_CACHE_MAX_ENTRIES = 8

_CACHE_MISS = object()

_cache_lock = threading.Lock()
_readiness_cache: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()
_cad_version_cache: OrderedDict[tuple[Any, ...], tuple[float, tuple[str | None, str]]] = (
    OrderedDict()
)
_blender_identities: dict[str | None, tuple[Any, ...]] = {}


def _cache_get(
    cache: OrderedDict[tuple[Any, ...], tuple[float, Any]],
    key: tuple[Any, ...],
) -> Any:
    with _cache_lock:
        try:
            expires_at, value = cache[key]
        except KeyError:
            return _CACHE_MISS
        if time.monotonic() >= expires_at:
            del cache[key]
            return _CACHE_MISS
        cache.move_to_end(key)
        return value


def _cache_put(
    cache: OrderedDict[tuple[Any, ...], tuple[float, Any]],
    key: tuple[Any, ...],
    value: Any,
    ttl: float,
) -> None:
    with _cache_lock:
        cache[key] = (time.monotonic() + ttl, value)
        cache.move_to_end(key)
        while len(cache) > _CACHE_MAX_ENTRIES:
            cache.popitem(last=False)


def _path_identity(path: Path) -> tuple[Any, ...]:
    try:
        info = path.stat()
    except OSError:
        return ("missing", str(path))
    return ("stat", str(path), info.st_mtime_ns, info.st_size)


def _interpreter_identity(python: str | None) -> tuple[Any, ...]:
    if not python:
        return ("current interpreter", sys.executable, *_path_identity(Path(sys.executable)))
    resolved = python
    if not os.path.isabs(resolved):
        located = shutil.which(resolved)
        if located:
            resolved = located
    target = Path(resolved).expanduser()
    return ("cad.python", str(python), str(resolved), *_path_identity(target))


def _blender_executable_identity(configured: str | None) -> tuple[Any, ...]:
    from .blender import find_blender
    from .errors import InvalidArgument

    try:
        found = find_blender(configured)
    except (InvalidArgument, OSError) as exc:
        return ("unresolved", configured, str(exc))
    if found is None:
        return ("not found", configured)
    return ("found", *_path_identity(Path(found)))


def _config_identity(loaded: LoadedConfig) -> tuple[Any, ...] | None:
    """Identity of everything the readiness probes depend on, or None to skip caching."""

    if loaded.path is None:
        return None
    config = loaded.config
    return (
        *_path_identity(Path(loaded.path)),
        config.cad.backend,
        config.cad.python,
        *_interpreter_identity(config.cad.python),
        config.render.backend,
        config.render.blender_path,
        *_blender_executable_identity(config.render.blender_path),
    )


def _clear_blender_version_cache() -> None:
    from .blender import blender_version

    clear = getattr(blender_version, "cache_clear", None)
    if clear is not None:
        clear()


def _note_blender_executable(configured: str | None) -> bool:
    """Record the executable identity; True when the cached version must be re-read."""

    identity = _blender_executable_identity(configured)
    with _cache_lock:
        previous = _blender_identities.get(configured, _CACHE_MISS)
        _blender_identities[configured] = identity
    return previous is _CACHE_MISS or previous != identity


def reset_capability_caches() -> None:
    """Drop cached probe results so the next call re-reads the real environment."""

    with _cache_lock:
        _readiness_cache.clear()
        _cad_version_cache.clear()
        _blender_identities.clear()
    _clear_blender_version_cache()
    from .sculta import clear_sculta_caches

    clear_sculta_caches()
    from .freecad import clear_freecad_caches

    clear_freecad_caches()
    from .engine_plugins import clear_configured_engine_caches

    clear_configured_engine_caches()


def probe_providers(cfg: LoadedConfig, secrets: Secrets) -> dict[str, Any]:
    config = cfg.config
    cloud = []
    for provider_id, entry in sorted(config.providers.cloud.items()):
        adapter = str(entry.get("adapter", provider_id)).strip().lower().replace("-", "_")
        if adapter == "hunyuan":
            env_id = os.environ.get(str(entry.get("secret_id_env") or ""))
            secret_id = env_id or secrets.provider_field(provider_id, "secret_id")
            secret_key = os.environ.get(
                str(entry.get("secret_key_env") or "")
            ) or secrets.provider_field(provider_id, "secret_key")
            has_key = bool(secret_id and secret_key)
            key_source = "env" if env_id else ("secrets" if secret_id else None)
        else:
            has_key = secrets.has_key(provider_id, api_key_env=entry.get("api_key_env"))
            key_source = secrets.key_source(provider_id, api_key_env=entry.get("api_key_env"))
        enabled = bool(entry.get("enabled", True))
        cloud.append(
            {
                "id": provider_id,
                "adapter": adapter,
                "enabled": enabled,
                "base_url": entry.get("base_url") or entry.get("region"),
                "model": entry.get("model"),
                "has_key": has_key,
                "key_source": key_source,
                "ready": bool(enabled and has_key),
                "views": list(multiview_slots(adapter)),
                "configured": True,
            }
        )
    local = []
    for provider_id, entry in sorted(config.providers.local.items()):
        command = entry.get("command")
        tokens = (
            command
            if isinstance(command, list)
            else ([command] if isinstance(command, str) else [])
        )
        executable = str(tokens[0]) if tokens else None
        available = bool(executable) and (
            Path(executable).expanduser().is_file() or bool(shutil.which(executable))
        )
        local.append(
            {
                "id": provider_id,
                "adapter": str(entry.get("adapter", provider_id)),
                "mode": str(entry.get("mode") or "both"),
                "enabled": bool(entry.get("enabled", True)),
                "command": executable,
                "available": available,
                "configured": True,
            }
        )
    return {
        "cloud": cloud,
        "local": local,
        "default": config.providers.default,
        "usable": [item["id"] for item in cloud if item["ready"]],
    }


def probe_images(cfg: LoadedConfig, secrets: Secrets) -> list[dict[str, Any]]:
    """Report text-to-image providers (concept art) without exposing keys."""
    entries: list[dict[str, Any]] = []
    for image_id, settings in sorted(cfg.config.images.items()):
        key = secrets.provider_key(image_id, api_key_env=settings.api_key_env)
        entries.append(
            {
                "id": image_id,
                "adapter": image_id,
                "enabled": settings.enabled,
                "model": settings.model,
                "base_url": settings.base_url,
                "size": settings.size,
                "has_key": key is not None,
                "key_source": secrets.key_source(image_id, api_key_env=settings.api_key_env),
                "ready": bool(settings.enabled and key),
            }
        )
    return entries


_BUILD123D_PROBE = "import importlib.metadata as m; print(m.version('build123d'))"


def _build123d_version(python: str | None) -> tuple[str | None, str]:
    """Return the build123d version in the CAD interpreter and where it was read.

    The default is the interpreter running Print3D; ``cad.python`` can point at a
    separate environment, in which case the version is read in a subprocess with
    the same scrubbed environment the worker will get.  That subprocess is
    cached per interpreter identity: it is the expensive part of ``route`` once
    ``cad.python`` is configured.
    """

    if not python:
        return _build123d_version_here()
    key = _interpreter_identity(python)
    cached = _cache_get(_cad_version_cache, key)
    if cached is not _CACHE_MISS:
        return cached
    result = _probe_build123d_version(python)
    _cache_put(_cad_version_cache, key, result, _CAD_VERSION_TTL_S)
    return result


def _build123d_version_here() -> tuple[str | None, str]:
    try:
        version = importlib.metadata.version("build123d")
    except importlib.metadata.PackageNotFoundError:
        return None, "current interpreter"
    return version, "current interpreter"


def _probe_build123d_version(python: str) -> tuple[str | None, str]:
    try:
        from .cad import clean_env

        completed = processes.run_capture(
            [python, "-I", "-c", _BUILD123D_PROBE],
            timeout=30,
            env=clean_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None, f"cad.python={python}"
    version = completed.stdout.strip() if completed.returncode == 0 else ""
    return (version or None), f"cad.python={python}"


def probe_cad(cfg: LoadedConfig) -> dict[str, Any]:
    backend = cfg.config.cad.backend
    if backend != "text2cad":
        return {
            "backend": backend,
            "available": False,
            "reason": f"CAD backend {backend!r} has no implementation yet",
            "hint": "Set cad.backend to 'text2cad'.",
        }
    python = cfg.config.cad.python
    version, source = _build123d_version(python)
    worker = Path(__file__).with_name("cad_worker.py")
    available = bool(version) and worker.is_file()
    reason = None
    if not version:
        reason = f"build123d is not installed in {source}"
    elif not worker.is_file():
        reason = f"cad_worker.py is missing next to {Path(__file__).name}"
    return {
        "backend": backend,
        "available": available,
        "interpreter": python or sys.executable,
        "checked_in": source,
        "build123d": version,
        "worker": str(worker) if worker.is_file() else None,
        "reason": reason,
        "hint": None
        if available
        else 'Install the CAD extra in that interpreter: `uv pip install "print3d[cad]"` '
        '(or `pip install "print3d[cad]"`), or set cad.python to one that has it. '
        "Run `print3d doctor` to check.",
    }


def probe_render(cfg: LoadedConfig) -> dict[str, Any]:
    """Report whether ``blender_run`` can start.

    ``blender_run`` always launches the Blender application (``find_blender``);
    ``render.backend`` is only a label kept for configuration compatibility, so
    availability is decided by the executable, not by the backend name.
    """

    from .blender import blender_version, find_blender
    from .errors import InvalidArgument
    from .render import REQUIRED_VERSION, version_tuple

    backend = cfg.config.render.backend
    required = ".".join(str(part) for part in REQUIRED_VERSION)
    try:
        found = find_blender(cfg.config.render.blender_path)
    except InvalidArgument as exc:
        found = None
        reason = str(exc)
        hint = exc.hint
    else:
        reason = None if found else "Blender application not found"
        hint = (
            None
            if found
            else "Install Blender, or set render.blender_path to the Blender executable."
        )

    version = ""
    too_old = False
    if found is not None:
        version = blender_version(cfg.config.render.blender_path or None)
        if version and version_tuple(version) < REQUIRED_VERSION:
            too_old = True
            reason = f"Blender {version} is older than {required}"
            hint = (
                "Install Blender 4.2+; 4.2 exports STL through bpy.ops.wm.stl_export, "
                "which this build relies on."
            )
    return {
        "backend": backend,
        "available": found is not None and not too_old,
        "executable": str(found) if found else None,
        "version": version or None,
        "min_version": required,
        "too_old": too_old,
        "bpy_importable": importlib.util.find_spec("bpy") is not None,
        "reason": reason,
        "hint": hint,
    }


def probe_readiness(
    loaded: LoadedConfig,
    secrets: Secrets,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    """Lightweight readiness used by ``route``: which backends this host can run.

    Mirrors ``build_capabilities(...)["cad"]["available"]``,
    ``["render"]["available"]`` and ``["providers"]["usable"]`` without building
    the full report.  The expensive CAD/Blender probes are cached (see the cache
    notes at the top); cloud providers are still probed live because a key can
    appear in the server environment at any time.
    """

    if refresh:
        reset_capability_caches()
    key = _config_identity(loaded)
    cached = _CACHE_MISS
    if key is not None:
        cached = _cache_get(_readiness_cache, key)
    if cached is not _CACHE_MISS:
        snapshot = dict(cached)
        # Provider readiness is cheap and env-sensitive (a key can appear in the
        # server environment at any time), so it is never served from the cache.
        providers = probe_providers(loaded, secrets)
        snapshot["cloud"] = list(providers.get("usable") or [])
        return snapshot

    # A cache miss may be caused by an upgraded/replaced Blender, so drop the
    # version memo before probing; otherwise the stale subprocess result wins.
    configured = loaded.config.render.blender_path
    if _note_blender_executable(configured):
        _clear_blender_version_cache()

    providers = probe_providers(loaded, secrets)
    cad = probe_cad(loaded)
    render = probe_render(loaded)
    snapshot = {
        "cad": bool(cad["available"]),
        "blender": bool(render["available"]),
        "cloud": list(providers.get("usable") or []),
    }
    if key is not None:
        _cache_put(_readiness_cache, key, snapshot, _READINESS_TTL_S)
    return dict(snapshot)


def probe_slicers(cfg: LoadedConfig, registry: Registry) -> list[dict[str, Any]]:
    slicers = []
    for target_name, target in sorted(cfg.config.targets.items()):
        adapter_known = registry.has("slicer", normalise_slicer(target.slicer))
        path_present = _exists(target.slicer_path) if target.slicer_path else None
        profiles_present = _exists(target.profiles_root) if target.profiles_root else None
        problems = []
        if not adapter_known:
            problems.append(f"no slicer adapter registered for {target.slicer!r}")
        if path_present is False:
            problems.append("slicer_path does not exist")
        if profiles_present is False:
            problems.append("profiles_root does not exist")
        slicers.append(
            {
                "target": target_name,
                "printer_model": target.printer_model,
                "slicer": target.slicer,
                "adapter_known": adapter_known,
                "slicer_path": target.slicer_path,
                "slicer_present": path_present,
                "profiles_root": target.profiles_root,
                "profiles_present": profiles_present,
                "available": not problems,
                "problems": problems,
            }
        )
    return slicers


def probe_printers(cfg: LoadedConfig, registry: Registry) -> list[dict[str, Any]]:
    printers = []
    for printer in cfg.config.printers:
        printers.append(
            {
                "id": printer.id,
                "model": printer.model,
                "adapter": printer.adapter,
                "base_url": printer.base_url,
                "toolheads": printer.toolheads,
                "adapter_known": registry.has("printer", printer.adapter.lower()),
                "configured": True,
            }
        )
    return printers


def build_capabilities(
    loaded: LoadedConfig,
    secrets: Secrets,
    registry: Registry,
) -> dict[str, Any]:
    """Full capability report.  Read-only: touches no network, writes nothing."""
    providers = probe_providers(loaded, secrets)
    images = probe_images(loaded, secrets)
    cad = probe_cad(loaded)
    engines = probe_engines(loaded, registry)
    render = probe_render(loaded)
    slicers = probe_slicers(loaded, registry)
    printers = probe_printers(loaded, registry)
    return {
        "ok": True,
        "writes_performed": False,
        "version": __version__,
        "providers": providers,
        "images": images,
        "cad": cad,
        "engines": engines,
        "render": render,
        "slicers": slicers,
        "printers": printers,
        "adapters": registry.snapshot(),
        "sandbox": processes.describe_limits(),
        "summary": {
            "cloud_providers_usable": len(providers["usable"]),
            "cloud_providers_ready": sum(1 for item in providers["cloud"] if item["ready"]),
            "image_providers_ready": sum(1 for item in images if item["ready"]),
            "local_providers": len(providers["local"]),
            "local_providers_ready": sum(
                1 for item in providers["local"] if item["available"] and item["enabled"]
            ),
            "cad_available": cad["available"],
            "render_available": render["available"],
            "slicers_available": sum(1 for item in slicers if item["available"]),
            "printers_configured": len(printers),
        },
        "warnings": loaded.warnings,
    }


def probe_engines(
    loaded: LoadedConfig,
    registry: Registry,
    *,
    detail: bool = False,
) -> list[dict[str, Any]]:
    """Every registered modelling engine, the default one first.

    Available engines carry the version they report.  Unavailable ones carry
    the reason and hint instead.  ``detail`` is for the CLI report only: it
    also includes the executable (or interpreter) path.
    """
    out: list[dict[str, Any]] = []
    names = sorted(registry.names("cad"), key=lambda name: (name != DEFAULT_ENGINE, name))
    for name in names:
        engine = registry.create("cad", name, cfg=loaded)
        info = engine.info
        probe = engine.probe()
        entry: dict[str, Any] = {
            "name": info.name,
            "available": bool(probe.get("available")),
            "default": name == DEFAULT_ENGINE,
            "parametric": bool(info.parametric),
            "step_input": bool(info.step_input),
            "outputs": list(info.outputs),
        }
        if entry["available"]:
            version = probe.get("version") or probe.get("build123d")
            if version:
                entry["version"] = str(version)
        else:
            for key in ("reason", "hint"):
                if probe.get(key):
                    entry[key] = probe[key]
        if detail:
            executable = probe.get("executable") or probe.get("interpreter")
            if executable:
                entry["executable"] = str(executable)
        out.append(entry)
    return out


def build_system_status(
    loaded: LoadedConfig,
    secrets: Secrets,
    workspace: Workspace,
    store: JobStore,
    registry: Registry,
) -> dict[str, Any]:
    """Cheap health report used by hosts on connect.  Never writes."""
    counts = store.counts()
    return {
        "ok": True,
        "writes_performed": False,
        "version": __version__,
        "python": platform.python_version(),
        "platform": f"{sys.platform}-{platform.machine()}",
        "workspace": {
            "root": str(workspace.root),
            "config_path": str(loaded.path) if loaded.path else None,
            "config_present": loaded.exists,
            "secrets_present": workspace.secrets_path.exists(),
        },
        "jobs": counts,
        "adapters": registry.snapshot(),
        "sandbox": processes.describe_limits(),
        "warnings": loaded.warnings,
    }
