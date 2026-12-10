"""Run Blender in background mode and turn a bpy script into a printable mesh.

The client model writes the script (text-to-3D); for image-to-3D it also gets
the picture as a normal MCP image block and may read the same file from
``sys.argv`` after ``--``.  Print3D provides the execution + export + preview +
geometry-check loop.

A run is three passes inside one Blender process:

1. ``blender_preflight.py`` — refuse unsupported builds before any scene code.
2. the user's ``scene.py`` — builds the scene (skipped when re-rendering STL).
3. ``blender_post.py`` — exports STL/GLB, collects scene facts, renders preview
   views and saves ``scene.blend``.

All passes share the scene in memory, so nothing is re-imported and every
artifact describes the same geometry.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import processes
from .cad import clean_env
from .errors import ErrorCode, InvalidArgument
from .mesh import stats_for_stl
from .numbers import is_finite_number
from .render import (
    RenderSpec,
    parse_result,
    parse_unsupported,
    parse_version,
    post_options,
    render_spec,
    write_gif,
)
from .workspace import atomic_write_text

DEFAULT_TIMEOUT_S = 300.0
MAX_OUTPUT_CHARS = 6000
#: Blender is memory hungry (~400 MB); concurrent builds queue rather than swap.
_DEFAULT_CONCURRENCY = 2
_OP_MARKER = re.compile(r"^PRINT3D_OP (\d+)/(\d+) (\S+)$")


@functools.lru_cache(maxsize=8)
def _semaphore(limit: int) -> threading.BoundedSemaphore:
    return threading.BoundedSemaphore(limit)


def blender_slots() -> threading.BoundedSemaphore:
    """The process-wide cap on concurrent Blender runs (env override)."""

    try:
        limit = int(os.environ.get("PRINT3D_BLENDER_CONCURRENCY", "") or _DEFAULT_CONCURRENCY)
    except ValueError:
        limit = _DEFAULT_CONCURRENCY
    return _semaphore(max(1, limit))


#: POSIX install locations, in priority order.  Config always wins.
BLENDER_CANDIDATES = (
    Path("/Applications/Blender.app/Contents/MacOS/Blender"),
    Path("/usr/local/bin/blender"),
    Path("/opt/homebrew/bin/blender"),
)

_VERSION_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_VERSION_OUTPUT_RE = re.compile(r"Blender\s+(\d+(?:\.\d+){1,2})")
_SCRIPT_NAMES = ("blender_preflight.py", "blender_post.py")


def _version_key(path: Path) -> tuple[int, int, int]:
    """Sort ``Blender 4.10`` above ``Blender 4.9`` instead of string-wise."""

    match = _VERSION_RE.search(path.name)
    if match is None:
        return (0, 0, 0)
    return tuple(int(part or 0) for part in match.groups())  # type: ignore[return-value]


def windows_blender_candidates() -> tuple[Path, ...]:
    """Blender installs on Windows: ``Program Files``, then a per-user copy.

    The vendor installer creates ``Blender Foundation\\Blender <version>\\blender.exe``;
    ``winget`` and the portable ZIP use the same layout under a different root.
    Newest version first.
    """

    roots: list[Path] = []
    for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        raw = os.environ.get(env_name)
        if not raw:
            continue
        base = Path(raw)
        if env_name == "LOCALAPPDATA":
            base = base / "Programs"
        vendor = base / "Blender Foundation"
        if not vendor.is_dir():
            continue
        versioned = sorted(
            (child for child in vendor.iterdir() if child.is_dir()),
            key=_version_key,
            reverse=True,
        )
        roots.extend(child / "blender.exe" for child in versioned)
        roots.append(vendor / "Blender" / "blender.exe")
    return tuple(roots)


def blender_candidates() -> tuple[Path, ...]:
    """Every path worth probing on this platform."""

    if processes.IS_WINDOWS:
        return windows_blender_candidates()
    return BLENDER_CANDIDATES


def _is_executable(path: Path) -> bool:
    """True for a file we can start; Windows has no execute bit to check."""

    if not path.is_file():
        return False
    return processes.IS_WINDOWS or os.access(path, os.X_OK)


def find_blender(explicit: str | None = None) -> Path | None:
    """Return the Blender executable to use, or ``None`` when not installed."""

    if explicit:
        path = Path(explicit).expanduser()
        if _is_executable(path):
            return path
        found = shutil.which(explicit)
        if found:
            return Path(found)
        raise InvalidArgument(
            f"Blender not found at {path}",
            hint="Set render.blender_path or pass blender_path= to blender_scene(action='build').",
        )
    for candidate in blender_candidates():
        if _is_executable(candidate):
            return candidate
    found = shutil.which("blender")
    return Path(found) if found else None


@functools.lru_cache(maxsize=8)
def blender_version(explicit: str | None = None) -> str:
    """``"5.3.0"`` for a usable install, ``""`` when it cannot be read.

    Only ``capabilities`` and ``doctor`` need this; a normal build learns the
    version from the preflight pass inside Blender, which costs no extra launch.
    """

    path = find_blender(explicit)
    if path is None:
        return ""
    try:
        completed = subprocess.run(
            [str(path), "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            env=clean_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    match = _VERSION_OUTPUT_RE.search(completed.stdout or completed.stderr or "")
    return match.group(1) if match else ""


def _copy_script(name: str, directory: Path) -> Path:
    """Materialise a bundled Blender pass next to the scene for traceability."""

    source = Path(__file__).resolve().with_name(name)
    if not source.is_file():  # pragma: no cover - broken install
        raise InvalidArgument(
            f"Bundled Blender script is missing: {name}",
            hint="Reinstall Print3D; blender_preflight.py and blender_post.py ship with it.",
        )
    target = directory / name
    atomic_write_text(target, source.read_text(encoding="utf-8"), mode=0o600)
    return target


@dataclass(slots=True)
class BlenderResult:
    ok: bool
    exit_code: int | None = None
    duration_s: float = 0.0
    stdout: str = ""
    stderr: str = ""
    checks: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    timed_out: bool = False
    hint: str | None = None
    error_code: str | None = None
    version: str = ""
    facts: dict[str, Any] | None = None
    render: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    #: ``{"index", "total", "verb", "at_s"}`` per ``PRINT3D_OP`` marker.
    ops: list[dict[str, Any]] = field(default_factory=list)
    #: True when the host asked to stop the build and the process tree was killed.
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "engine": "blender",
            "exit_code": self.exit_code,
            "duration_s": round(self.duration_s, 3),
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "version": self.version,
            "checks": self.checks,
            "artifacts": sorted(self.artifacts),
            "error": self.error,
            "error_code": self.error_code,
            "stdout_tail": self.stdout[-2000:],
            "stderr_tail": self.stderr[-2000:],
            "hint": self.hint,
        }
        if self.facts is not None:
            payload["facts"] = self.facts
        if self.render is not None:
            payload["render"] = self.render
        if self.warnings:
            payload["warnings"] = self.warnings
        if self.ops:
            payload["ops"] = self.ops
        return payload


def _artifacts(directory: Path, spec: RenderSpec) -> dict[str, str]:
    """Every reviewable file a run produced, keyed by stored name."""

    found: dict[str, str] = {}
    for name in ("model.stl", "model.glb", "scene.blend"):
        path = directory / name
        if path.is_file() and path.stat().st_size:
            found[name] = str(path)
    for pattern in ("render_*.png", "turntable_*.png"):
        for path in sorted(directory.glob(pattern)):
            if path.stat().st_size:
                found[path.name] = str(path)
    frames = sorted(directory.glob("turntable_*.png"))
    if spec.mode == "turntable" and write_gif(frames, directory / "turntable.gif"):
        found["turntable.gif"] = str(directory / "turntable.gif")
    return found


def run_blender(
    script: str | None = None,
    *,
    workdir: str | Path,
    image: str | Path | None = None,
    blender_path: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_output_chars: int = MAX_OUTPUT_CHARS,
    render: RenderSpec | str = "views",
    import_stl: str | Path | None = None,
    save_blend: bool = True,
    cancel: threading.Event | None = None,
) -> BlenderResult:
    """Run the Blender passes, then export, inspect and (optionally) render.

    ``script`` builds the scene; ``import_stl`` instead loads a stored STL and
    only runs the finishing pass (the preview/repair path).  ``render`` is a
    :class:`RenderSpec` or a mode name (``none``/``views``/``hero``/``turntable``).
    """

    if not is_finite_number(timeout_s) or timeout_s <= 0:
        raise InvalidArgument("timeout must be a positive finite number")
    if not script and not import_stl:
        raise InvalidArgument(
            "Pass a bpy script= or an import_stl= file",
            hint="The finishing pass needs something to export.",
        )
    spec = render if isinstance(render, RenderSpec) else render_spec(render)
    blender = find_blender(blender_path)
    if blender is None:
        return BlenderResult(
            ok=False,
            error="Blender is not installed or not on the usual paths.",
            hint="Install Blender 4.2+, then set render.blender_path in config.json.",
            error_code=ErrorCode.ADAPTER_UNAVAILABLE.value,
        )

    directory = Path(workdir)
    directory.mkdir(parents=True, exist_ok=True)
    stl_source: Path | None = None
    if import_stl is not None:
        stl_source = Path(import_stl).expanduser().resolve()
        if not stl_source.is_file():
            raise InvalidArgument(
                f"STL not found: {stl_source}",
                hint="Pass a built revision's model.stl.",
            )

    scene_path: Path | None = None
    if script:
        scene_path = directory / "scene.py"
        atomic_write_text(scene_path, script, mode=0o600)
    preflight_path = _copy_script("blender_preflight.py", directory)
    post_path = _copy_script("blender_post.py", directory)

    env = clean_env()
    # Blender reads TMPDIR on POSIX and TEMP/TMP on Windows; give it a scratch
    # directory inside the workdir on every platform so nothing leaks into the
    # user's own temp space.
    scratch = directory / "tmp"
    scratch.mkdir(exist_ok=True)
    env.update(
        {
            "PRINT3D_BLENDER_OUT": str(directory),
            "PRINT3D_BLENDER_OPTIONS": json.dumps(
                post_options(spec, import_stl=stl_source, save_blend=save_blend)
            ),
            "BLENDER_USER_CONFIG": str(directory / ".blender-config"),
            "BLENDER_USER_SCRIPTS": str(directory / ".blender-scripts"),
            "BLENDER_USER_DATAFILES": str(directory / ".blender-data"),
            "TMPDIR": str(scratch),
            "TEMP": str(scratch),
            "TMP": str(scratch),
        }
    )

    extra: list[str] = []
    if image:
        image_path = Path(image).expanduser().resolve()
        if not image_path.is_file():
            raise InvalidArgument(
                f"Image not found: {image_path}",
                hint="Pass an existing PNG/JPEG/WebP path as image=.",
            )
        extra = [str(image_path)]

    command = [
        str(blender),
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "--python",
        str(preflight_path),
    ]
    if scene_path is not None:
        command.extend(["--python", str(scene_path)])
    command.extend(["--python", str(post_path)])
    if extra:
        command.extend(["--", *extra])

    ops: list[dict[str, Any]] = []
    with blender_slots():
        started = time.monotonic()

        def observe(line: str) -> None:
            match = _OP_MARKER.match(line)
            if match:
                ops.append(
                    {
                        "index": int(match.group(1)),
                        "total": int(match.group(2)),
                        "verb": match.group(3),
                        "at_s": round(time.monotonic() - started, 3),
                    }
                )

        bounded = processes.run_bounded(
            command,
            cwd=directory,
            env=env,
            timeout=timeout_s,
            on_stdout_line=observe,
            cancel=cancel,
        )
    if bounded.start_error is not None:
        return BlenderResult(ok=False, error=f"Could not start Blender: {bounded.start_error}")
    if bounded.cancelled:
        return BlenderResult(
            ok=False,
            exit_code=None,
            duration_s=bounded.duration_s,
            stdout=bounded.stdout[-max_output_chars:],
            stderr=bounded.stderr[-max_output_chars:],
            cancelled=True,
            ops=ops,
            error="Blender build cancelled by request",
            hint="Re-run blender_scene(action='build', ...) when you are ready; nothing was kept.",
        )
    if bounded.timed_out:
        return BlenderResult(
            ok=False,
            exit_code=None,
            duration_s=bounded.duration_s,
            stdout=bounded.stdout[-max_output_chars:],
            stderr=bounded.stderr[-max_output_chars:],
            timed_out=True,
            ops=ops,
            error=f"Blender exceeded the {timeout_s:g}s budget",
            hint=(
                f"Stopped during op {ops[-1]['index']}/{ops[-1]['total']} ({ops[-1]['verb']}). "
                if ops
                else ""
            )
            + "Reduce subdivision/modifier counts or the render size, or raise render.timeout_s.",
        )
    elapsed = bounded.duration_s
    exit_code = bounded.exit_code
    stdout = bounded.stdout[-max_output_chars:]
    stderr = bounded.stderr[-max_output_chars:]
    unsupported = parse_unsupported(stdout)
    if unsupported:
        found = str(unsupported.get("version") or "unknown")
        required = str(unsupported.get("required") or "4.2")
        return BlenderResult(
            ok=False,
            exit_code=exit_code,
            duration_s=elapsed,
            stdout=stdout,
            stderr=stderr,
            version=found,
            error=f"Blender {found} is not supported (need {required}+)",
            hint=(
                "Upgrade Blender, or point render.blender_path at a 4.2+ install; "
                "`print3d doctor` reports the version it finds."
            ),
            error_code=ErrorCode.BLENDER_TOO_OLD.value,
        )

    payload = parse_result(stdout) or {}
    version = parse_version(stdout) or str(payload.get("version") or "")
    warnings = [str(item) for item in payload.get("warnings") or []]

    if exit_code != 0:
        detail = str(payload.get("error") or "").strip()
        return BlenderResult(
            ok=False,
            exit_code=exit_code,
            duration_s=elapsed,
            stdout=stdout,
            stderr=stderr,
            version=version,
            warnings=warnings,
            error=f"Blender exited with code {exit_code}" + (f": {detail}" if detail else ""),
            hint="Read stderr_tail; the bpy script raised before exporting.",
        )

    stl_path = directory / "model.stl"
    if not stl_path.is_file() or stl_path.stat().st_size <= 84:
        return BlenderResult(
            ok=False,
            exit_code=exit_code,
            duration_s=elapsed,
            stdout=stdout,
            stderr=stderr,
            version=version,
            warnings=warnings,
            error="Blender finished without exporting a mesh",
            hint="The script must leave at least one MESH object in the scene.",
        )

    artifacts = _artifacts(directory, spec)
    try:
        checks = stats_for_stl(stl_path)
    except (OSError, ValueError) as exc:
        return BlenderResult(
            ok=False,
            exit_code=exit_code,
            duration_s=elapsed,
            stdout=stdout,
            stderr=stderr,
            artifacts=artifacts,
            version=version,
            warnings=warnings,
            error=f"Exported STL could not be inspected: {exc}",
        )
    checks["engine"] = "blender"
    if version:
        checks["version"] = version
    return BlenderResult(
        ok=True,
        exit_code=exit_code,
        duration_s=elapsed,
        stdout=stdout,
        stderr=stderr,
        checks=checks,
        artifacts=artifacts,
        version=version,
        facts=payload.get("facts"),
        render=payload.get("render"),
        warnings=warnings,
        ops=ops,
        hint=(
            "Open viewer_file for an interactive look, or model_preview; "
            "render images are listed in artifacts when render was enabled."
        ),
    )
