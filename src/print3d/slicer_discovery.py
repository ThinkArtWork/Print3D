"""Slicer executable discovery, identification and probe results."""

from __future__ import annotations

import contextlib
import functools
import os
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import processes
from .cache import Cache, content_key, file_sha256, open_cache
from .cad import clean_env
from .errors import InvalidArgument

_VERSION_RE = re.compile(
    r"(OrcaSlicer|Snapmaker[_ ]Orca|BambuStudio|PrusaSlicer)[-_ ]?v?(\d+(?:\.\d+)+)"
)

SLICE_ID_RE = re.compile(r"^s_[A-Za-z0-9_]{6,64}$")

#: Workspace cache namespace and schema version for ``--help`` probe results.
PROBE_CACHE_NAMESPACE = "slicer"
PROBE_CACHE_SCHEMA = "slicer-probe-v1"
PROBE_CACHE_MAX_BYTES = 16 * 1024 * 1024

SLICER_CANDIDATES = (
    "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
    "~/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
    "/Applications/Snapmaker Orca.app/Contents/MacOS/Snapmaker_Orca",
    "~/Applications/Snapmaker Orca.app/Contents/MacOS/Snapmaker_Orca",
    "/usr/local/bin/orca-slicer",
    "/opt/homebrew/bin/orca-slicer",
)

SLICER_PROGRAM_NAMES = (
    "orca-slicer",
    "orca-slicer.exe",
    "OrcaSlicer",
    "OrcaSlicer.exe",
    "snapmaker-orca",
    "snapmaker-orca.exe",
    "Snapmaker_Orca.exe",
)

ADAPTER_CANDIDATES: dict[str, tuple[str, ...]] = {
    "orca": SLICER_CANDIDATES,
    "prusaslicer": (
        "/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
        "~/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
        "/usr/local/bin/prusa-slicer",
        "/opt/homebrew/bin/prusa-slicer",
    ),
    "bambustudio": (
        "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
        "~/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
        "/usr/local/bin/bambu-studio",
        "/opt/homebrew/bin/bambu-studio",
    ),
}

ADAPTER_PROGRAM_NAMES: dict[str, tuple[str, ...]] = {
    "orca": SLICER_PROGRAM_NAMES,
    "prusaslicer": ("prusa-slicer", "prusa-slicer.exe", "PrusaSlicer", "PrusaSlicer.exe"),
    "bambustudio": ("bambu-studio", "bambu-studio.exe", "BambuStudio", "BambuStudio.exe"),
}

SLICER_ADAPTERS: tuple[str, ...] = ("orca", "prusaslicer", "bambustudio")

_SLICER_ALIASES = {
    "orca": "orca",
    "orcaslicer": "orca",
    "orca_slicer": "orca",
    "snapmaker_orca": "orca",
    "snapmakerorca": "orca",
    "prusa": "prusaslicer",
    "prusaslicer": "prusaslicer",
    "prusa_slicer": "prusaslicer",
    "bambu": "bambustudio",
    "bambustudio": "bambustudio",
    "bambu_studio": "bambustudio",
    "bambu-studio": "bambustudio",
}

#: ``<program files>/<folder>/<exe>`` install locations per adapter on Windows.
_WINDOWS_FOLDERS: dict[str, tuple[tuple[str, str], ...]] = {
    "prusaslicer": (
        ("PrusaSlicer", "prusa-slicer-console.exe"),
        ("PrusaSlicer", "prusa-slicer.exe"),
        ("PrusaSlicer", "PrusaSlicer.exe"),
    ),
    "bambustudio": (
        ("Bambu Studio", "bambu-studio.exe"),
        ("BambuStudio", "bambu-studio.exe"),
    ),
    "orca": (
        ("OrcaSlicer", "orca-slicer.exe"),
        ("OrcaSlicer", "OrcaSlicer.exe"),
        ("Snapmaker Orca", "Snapmaker_Orca.exe"),
        ("Snapmaker_Orca", "Snapmaker_Orca.exe"),
        ("OrcaSlicer", os.path.join("bin", "orca-slicer.exe")),
    ),
}

#: ``(POSIX, Windows)`` install instructions per adapter.
_INSTALL_HINTS: dict[str, tuple[str, str]] = {
    "prusaslicer": (
        "Install PrusaSlicer into /Applications, or set targets.<name>.slicer_path to the prusa-slicer binary.",
        "Install PrusaSlicer, or set targets.<name>.slicer_path to "
        '"C:\\Program Files\\Prusa3D\\PrusaSlicer\\prusa-slicer-console.exe".',
    ),
    "bambustudio": (
        "Install Bambu Studio into /Applications, or set targets.<name>.slicer_path to the bambu-studio binary.",
        "Install Bambu Studio, or set targets.<name>.slicer_path to "
        '"C:\\Program Files\\Bambu Studio\\bambu-studio.exe".',
    ),
    "orca": (
        "Install OrcaSlicer into /Applications, or set targets.<name>.slicer_path to the binary.",
        "Install OrcaSlicer, or set targets.<name>.slicer_path to "
        '"C:\\\\Program Files\\\\OrcaSlicer\\\\orca-slicer.exe".',
    ),
}


def normalise_slicer(name: str | None) -> str:
    """Map a configured slicer name onto a registered adapter name.

    Unknown names are returned lower-cased so an error can quote them back.
    """
    key = "_".join((name or "").strip().lower().replace("-", " ").split()) or "orca"
    return _SLICER_ALIASES.get(key, key)


def new_slice_id() -> str:
    """Return a fresh slice id such as ``s_20261114T083000Z_ab12cd``."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return f"s_{stamp}_{os.urandom(3).hex()}"


def validate_slice_id(value: str) -> str:
    text = (value or "").strip()
    if not SLICE_ID_RE.match(text):
        raise InvalidArgument(
            f"Invalid slice id: {value!r}",
            hint="Slice ids look like s_20261114T083000Z_ab12cd; use slice(action='inspect').",
        )
    return text


def windows_slicer_candidates(adapter: str = "orca") -> tuple[Path, ...]:
    """Vendor install locations on Windows for the requested adapter."""

    roots: list[Path] = []
    folders = _WINDOWS_FOLDERS.get(adapter, _WINDOWS_FOLDERS["orca"])
    for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        raw = os.environ.get(env_name)
        if not raw:
            continue
        base = Path(raw)
        if env_name == "LOCALAPPDATA":
            base = base / "Programs"
        for folder, exe in folders:
            roots.append(base / folder / exe)
    return tuple(roots)


def slicer_candidates(adapter: str = "orca") -> tuple[Path, ...]:
    """Every install path worth probing for ``adapter`` on this platform."""

    adapter = normalise_slicer(adapter)
    if processes.IS_WINDOWS:
        return windows_slicer_candidates(adapter)
    return tuple(Path(item).expanduser() for item in ADAPTER_CANDIDATES.get(adapter, ()))


def find_slicer(explicit: str | None = None, *, adapter: str = "orca") -> Path | None:
    """Locate the slicer binary: explicit config first, then known paths."""

    adapter = normalise_slicer(adapter)
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise InvalidArgument(
                f"Slicer not found: {path}",
                hint=f"Set targets.<name>.slicer_path to the {adapter} binary.",
            )
        return path

    for path in slicer_candidates(adapter):
        if path.is_file():
            return path

    for name in ADAPTER_PROGRAM_NAMES.get(adapter, ()):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def install_hint(adapter: str = "orca") -> str:
    """Where to get a slicer, worded for this platform and adapter."""

    posix, windows = _INSTALL_HINTS.get(normalise_slicer(adapter), _INSTALL_HINTS["orca"])
    return windows if processes.IS_WINDOWS else posix


@dataclass(slots=True)
class SlicerInfo:
    found: bool
    path: str | None = None
    version: str | None = None
    supports_statistics: bool = False
    supports_datadir: bool = False
    #: ``False`` when ``--help`` printed nothing, so the flag list is unverified.
    help_text_verified: bool = True
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def file_digest(path: Path, missing: str = "") -> str:
    """SHA-256 of *path*, or *missing* when it cannot be read."""
    try:
        return file_sha256(path)
    except OSError:
        return missing


def binary_identity(binary: Path) -> tuple[str, int, int] | None:
    """Resolved path, mtime and size: enough to notice a replaced or updated binary."""
    try:
        stat = binary.stat()
        resolved = str(binary.resolve())
    except OSError:
        return None
    return resolved, stat.st_mtime_ns, stat.st_size


def open_slicer_cache(
    cache_root: str | os.PathLike[str] | None, namespace: str, schema: str
) -> Cache | None:
    """Open a workspace slicer cache namespace; ``None`` when unavailable."""
    if cache_root is None:
        return None
    try:
        return open_cache(cache_root, namespace, schema=schema)
    except (OSError, ValueError):
        return None


@functools.lru_cache(maxsize=1)
def _probe_code_fingerprint() -> str:
    """Hash the code that interprets ``--help``; a parser change invalidates cached probes."""
    return file_digest(Path(__file__))


def _cached_info(data: Any) -> SlicerInfo | None:
    """Rebuild a :class:`SlicerInfo` from a stored probe, or ``None`` if malformed."""
    if not isinstance(data, dict) or not isinstance(data.get("found"), bool):
        return None

    def strings(value: Any) -> list[str]:
        return [str(item) for item in value] if isinstance(value, list) else []

    path = data.get("path")
    version = data.get("version")
    return SlicerInfo(
        found=bool(data["found"]),
        path=path if isinstance(path, str) else None,
        version=version if isinstance(version, str) else None,
        supports_statistics=bool(data.get("supports_statistics")),
        supports_datadir=bool(data.get("supports_datadir")),
        help_text_verified=bool(data.get("help_text_verified", True)),
        problems=strings(data.get("problems")),
        warnings=strings(data.get("warnings")),
    )


def probe_slicer(
    path: Path | str | None,
    *,
    adapter: str = "orca",
    cache_root: str | os.PathLike[str] | None = None,
) -> SlicerInfo:
    """Run ``--help`` and learn the version and supported flags.

    Silence is not failure.  OrcaSlicer on Windows can exit successfully without
    printing any help text; treating that as "not usable" would disable slicing on
    a working install, so the adapter records that the flags were unverified and
    leaves the final verdict to a real slice.

    ``--help`` costs ~80 ms on the real binaries and the answer only changes when
    the executable does, so when *cache_root* is given a successful, verified
    probe is cached in the workspace ``slicer`` namespace.  The key covers the
    resolved binary (path, mtime, size), the adapter and this module's source, so
    an updated binary or a changed flag parser misses; an unverified probe (no
    help text) is never cached.  Test binaries pass ``cache_root=None`` to keep
    every probe real.
    """
    if path is None:
        return SlicerInfo(found=False, problems=["no slicer binary found"])

    binary = Path(path).expanduser()
    if not binary.is_file():
        return SlicerInfo(found=False, path=str(binary), problems=["binary does not exist"])

    adapter_name = normalise_slicer(adapter)
    identity = binary_identity(binary)
    cache = (
        open_slicer_cache(cache_root, PROBE_CACHE_NAMESPACE, PROBE_CACHE_SCHEMA)
        if identity is not None
        else None
    )
    key = ""
    if cache is not None and identity is not None:
        key = content_key("probe-v1", adapter_name, *identity, _probe_code_fingerprint())
        cached = cache.get_json(key)
        if cached is not None and binary_identity(binary) == identity:
            info = _cached_info(cached)
            if info is not None:
                # ``path`` reflects the spelling the caller used, not the probe.
                info.path = str(binary)
                return info

    info = _probe_uncached(binary, adapter_name)

    if (
        cache is not None
        and key
        and info.found
        and info.help_text_verified
        and binary_identity(binary) == identity
    ):
        with contextlib.suppress(OSError, ValueError):
            cache.put_json(key, info.to_dict())
            cache.prune(max_bytes=PROBE_CACHE_MAX_BYTES)
    return info


def _probe_uncached(binary: Path, adapter: str) -> SlicerInfo:
    """The real ``--help`` subprocess behind :func:`probe_slicer`."""
    try:
        proc = processes.run_capture(
            [str(binary), "--help"],
            timeout=30,
            env=clean_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return SlicerInfo(found=False, path=str(binary), problems=[f"--help failed: {exc}"])

    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if not text.strip():
        return SlicerInfo(
            found=True,
            path=str(binary),
            help_text_verified=False,
            warnings=[
                "--help produced no output, so the CLI flags could not be verified; "
                "run one real slice to confirm the adapter works."
            ],
        )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    version = None
    for line in lines:
        match = _VERSION_RE.search(line)
        if match:
            version = match.group(0)
            break
    if version is None and lines:
        version = lines[0]

    supports_statistics = "--export-statistics" in text
    supports_datadir = "--datadir" in text
    problems: list[str] = []
    if adapter == "prusaslicer":
        if "--load" not in text:
            problems.append("CLI does not advertise --load")
        if "--export-gcode" not in text and "--gcode" not in text:
            problems.append("CLI does not advertise --export-gcode")
    else:
        if "--load-settings" not in text:
            problems.append("CLI does not advertise --load-settings")
        if "--slice" not in text:
            problems.append("CLI does not advertise --slice")
    return SlicerInfo(
        found=True,
        path=str(binary),
        version=version,
        supports_statistics=supports_statistics,
        supports_datadir=supports_datadir,
        problems=problems,
    )
