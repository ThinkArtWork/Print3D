"""Content-addressed cache for expensive, deterministic work.

Print3D redoes work on content that did not change: the same STL is parsed for
printability on every build, the same STEP is probed for holes on every
measurement, the same inputs are handed to the slicer again.  Those are pure
functions of bytes plus code, so their results can live on disk under
``<workspace>/cache`` and be compared by content hash instead of recomputed.

Rules that keep the cache honest:

* The caller owns the key and includes every input that can change the result —
  the content hashes and the hash of the code that produced it.  Nothing here
  guesses; a stale key is a caller bug, so keys carry a schema/version too.
* An entry becomes visible only after ``ready.json`` is written, so a crash
  mid-write cannot serve a half-written value.
* ``get_*`` returns ``None`` on any error; the caller recomputes.  A cache is
  never the source of truth and never raises into a tool call.
* Entries older than ``max_age_s`` are ignored even if the key matches.  This
  bounds the blast radius of a code change that forgot to bump the key (for
  example a build123d upgrade under an unchanged interpreter path).
* ``prune`` keeps the directory under a byte budget, oldest entry first.

The module is deliberately small and dependency-free so both server code and
tests can use it without loading the CAD stack.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .workspace import atomic_write_bytes, atomic_write_text

__all__ = ["Cache", "content_key", "file_sha256", "open_cache"]

#: Bump when the on-disk layout changes; old entries stop matching.
SCHEMA = "p3c1"

#: Default freshness window.  Six hours covers one working session; a restart
#: plus an upgrade starts cold, which is the conservative failure mode.
DEFAULT_MAX_AGE_S = 6 * 60 * 60

#: Default budget for one namespace; pruning starts above it.
DEFAULT_MAX_BYTES = 256 * 1024 * 1024

_READY = "ready.json"
_CHUNK = 1 << 20


def content_key(*parts: object) -> str:
    """Stable hex key over ``parts``; ``None`` and misses are distinct bytes."""
    digest = hashlib.sha256()
    for part in parts:
        if isinstance(part, bytes):
            data = b"b:" + part
        elif isinstance(part, Path):
            data = b"p:" + str(part).encode("utf-8")
        elif isinstance(part, str):
            data = b"s:" + part.encode("utf-8")
        else:
            data = b"r:" + repr(part).encode("utf-8")
        digest.update(str(len(data)).encode("ascii"))
        digest.update(b":")
        digest.update(data)
    return digest.hexdigest()


def file_sha256(path: str | os.PathLike[str]) -> str:
    """sha256 of a file, streamed; used as the content half of most keys."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _is_fresh(modified: float, max_age_s: float | None) -> bool:
    return max_age_s is None or (time.time() - modified) <= max_age_s


class Cache:
    """One cache namespace inside a workspace ``cache`` directory.

    ``schema`` is folded into the directory name so a layout change cannot read
    entries written by the previous layout.
    """

    def __init__(
        self,
        root: str | os.PathLike[str],
        namespace: str,
        *,
        schema: str = SCHEMA,
        max_age_s: float | None = DEFAULT_MAX_AGE_S,
    ) -> None:
        cleaned = "".join(ch for ch in namespace if ch.isalnum() or ch in "-_")
        if not cleaned:
            raise ValueError("cache namespace must contain a letter or digit")
        self.root = Path(root) / cleaned / schema
        self.namespace = cleaned
        self.schema = schema
        self.max_age_s = max_age_s

    # -- layout ---------------------------------------------------------

    def entry_dir(self, key: str) -> Path:
        return self.root / key[:2] / key

    def _ready(self, key: str) -> dict[str, Any] | None:
        ready_path = self.entry_dir(key) / _READY
        try:
            modified = ready_path.stat().st_mtime
        except OSError:
            return None
        if not _is_fresh(modified, self.max_age_s):
            return None
        try:
            data = json.loads(ready_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _names(self, key: str) -> list[str]:
        ready = self._ready(key)
        names = ready.get("names") if ready else None
        return [str(name) for name in names] if isinstance(names, list) else []

    def _put(self, key: str, files: Mapping[str, bytes | str | Path]) -> None:
        """Write ``files`` into one entry, then publish it with ``ready.json``."""
        directory = self.entry_dir(key)
        directory.mkdir(parents=True, exist_ok=True)
        names: list[str] = []
        for name, source in files.items():
            if not name or "/" in name or "\\" in name or name == _READY:
                raise ValueError(f"invalid cache file name {name!r}")
            target = directory / name
            if isinstance(source, bytes):
                atomic_write_bytes(target, source)
            elif isinstance(source, str):
                atomic_write_text(target, source)
            else:
                source = Path(source)
                data = source.read_bytes()
                atomic_write_bytes(target, data)
            names.append(name)
        marker = json.dumps(
            {"schema": self.schema, "namespace": self.namespace, "names": names},
            sort_keys=True,
        )
        atomic_write_text(directory / _READY, marker)

    # -- scalar/JSON values --------------------------------------------

    def get_json(self, key: str, name: str = "value.json") -> Any | None:
        """Return a cached JSON value, or ``None`` when absent/unreadable."""
        if name not in self._names(key):
            return None
        try:
            return json.loads((self.entry_dir(key) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def put_json(self, key: str, value: Any, name: str = "value.json") -> None:
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self._put(key, {name: payload})

    # -- file artifacts --------------------------------------------------

    def has_file(self, key: str, name: str) -> bool:
        return name in self._names(key) and (self.entry_dir(key) / name).is_file()

    def materialize(self, key: str, name: str, destination: str | os.PathLike[str]) -> bool:
        """Copy cached ``name`` onto ``destination``; ``False`` when absent."""
        if not self.has_file(key, name):
            return False
        source = self.entry_dir(key) / name
        destination = Path(destination)
        try:
            data = source.read_bytes()
        except OSError:
            return False
        atomic_write_bytes(destination, data)
        return True

    def put_files(self, key: str, files: Mapping[str, str | os.PathLike[str]]) -> None:
        """Store existing files by name (``str`` names are copied as bytes)."""
        self._put(key, {name: Path(path) for name, path in files.items()})

    # -- housekeeping ----------------------------------------------------

    def maybe_prune(
        self, *, max_bytes: int = DEFAULT_MAX_BYTES, min_interval_s: float = 3600.0
    ) -> int:
        """Prune at most once per interval so writes do not walk the tree every time."""

        marker = self.root / ".prune-stamp"
        now = time.time()
        try:
            if marker.is_file() and now - marker.stat().st_mtime < min_interval_s:
                return 0
        except OSError:
            pass
        removed = self.prune(max_bytes=max_bytes)
        with contextlib.suppress(OSError):
            atomic_write_text(marker, str(now))
        return removed

    def prune(self, max_bytes: int = DEFAULT_MAX_BYTES) -> int:
        """Drop oldest entries until the namespace fits; returns entries removed."""
        entries: list[tuple[float, int, Path]] = []
        total = 0
        for bucket in self.root.glob("*/*"):
            if not bucket.is_dir():
                continue
            size = 0
            for directory, _, filenames in os.walk(bucket):
                for filename in filenames:
                    with contextlib.suppress(OSError):
                        size += os.path.getsize(os.path.join(directory, filename))
            try:
                modified = (bucket / _READY).stat().st_mtime
            except OSError:
                modified = bucket.stat().st_mtime
            entries.append((modified, size, bucket))
            total += size
        removed = 0
        for _, size, bucket in sorted(entries):
            if total <= max_bytes:
                break
            with contextlib.suppress(OSError):
                shutil.rmtree(bucket)
                total -= size
                removed += 1
        # Drop empty buckets so the tree does not grow forever.
        for bucket in self.root.glob("*"):
            if bucket.is_dir() and not any(bucket.iterdir()):
                with contextlib.suppress(OSError):
                    bucket.rmdir()
        return removed


def open_cache(
    workspace_root: str | os.PathLike[str],
    namespace: str,
    *,
    schema: str = SCHEMA,
    max_age_s: float | None = DEFAULT_MAX_AGE_S,
) -> Cache:
    """Cache located under ``<workspace>/cache/<namespace>``."""
    return Cache(
        Path(workspace_root) / "cache",
        namespace,
        schema=schema,
        max_age_s=max_age_s,
    )
