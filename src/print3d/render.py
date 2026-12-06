"""Render options for the Blender path, and parsing of what Blender reported.

This module is host-side only: no ``bpy`` import, so it can be unit-tested and
used by ``capabilities``.  ``blender_post.py`` receives the same options as a
JSON blob in ``PRINT3D_BLENDER_OPTIONS`` and is the only place that talks to
Blender's render API.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import InvalidArgument

RESULT_PREFIX = "PRINT3D_BLENDER_RESULT "
VERSION_PREFIX = "PRINT3D_BLENDER_VERSION "
UNSUPPORTED_PREFIX = "PRINT3D_BLENDER_UNSUPPORTED "

#: Blender 4.2+ has the C++ STL operators and an EEVEE Next build; older 4.x is
#: untested and 3.x cannot run the export pass at all.
REQUIRED_VERSION = (4, 2)

VIEWS = ("iso", "front", "top", "right")

#: ``mode`` -> resolution, samples and engine.  ``views`` is the feedback loop
#: default: fast enough to run on every build, good enough to judge shape.
_PRESETS: dict[str, dict[str, Any]] = {
    "views": {"width": 400, "height": 300, "samples": 16, "engine": "CYCLES"},
    "hero": {"width": 1200, "height": 900, "samples": 64, "engine": "CYCLES"},
    "turntable": {"width": 480, "height": 360, "samples": 16, "engine": "CYCLES"},
}
MODES = ("none", *sorted(_PRESETS))
DEFAULT_MODE = "views"
DEFAULT_TURNTABLE_FRAMES = 8


@dataclass(frozen=True, slots=True)
class RenderSpec:
    """What ``blender_post.py`` should render, and at what size."""

    mode: str = DEFAULT_MODE
    views: tuple[str, ...] = VIEWS
    width: int = 400
    height: int = 300
    samples: int = 16
    engine: str = "CYCLES"
    turntable_frames: int = DEFAULT_TURNTABLE_FRAMES

    @property
    def enabled(self) -> bool:
        return self.mode != "none"

    def options(self) -> dict[str, Any]:
        """The JSON body handed to the in-Blender pass."""

        return {
            "mode": self.mode,
            "views": list(self.views),
            "width": self.width,
            "height": self.height,
            "samples": self.samples,
            "engine": self.engine,
            "turntable_frames": self.turntable_frames,
        }

    def summary(self) -> dict[str, Any]:
        """Compact description for the tool result (no file paths, no noise)."""

        return {
            "mode": self.mode,
            "views": list(self.views),
            "width": self.width,
            "height": self.height,
            "samples": self.samples,
            "engine": self.engine.lower(),
            **({"frames": self.turntable_frames} if self.mode == "turntable" else {}),
        }


def render_spec(
    mode: str = "",
    views: str = "",
    *,
    samples: int = 0,
    width: int = 0,
    height: int = 0,
) -> RenderSpec:
    """Validate the tool arguments and apply the preset.

    ``mode`` and ``views`` are accepted as forgiving strings (``"iso, front"``);
    the preset wins for size/samples unless the caller overrides them.
    """

    mode = (mode or DEFAULT_MODE).strip().lower()
    if mode not in MODES:
        raise InvalidArgument(
            f"Unknown render mode: {mode!r}",
            hint="Use one of: " + ", ".join(MODES),
            details={"modes": list(MODES)},
        )
    if mode == "none":
        return RenderSpec(mode="none", views=(), width=0, height=0, samples=0)

    preset = _PRESETS[mode]
    chosen = _parse_views(views) if views else VIEWS
    if mode == "turntable":
        chosen = ()
    elif mode == "hero" and not views:
        chosen = ("iso",)
    spec = RenderSpec(
        mode=mode,
        views=chosen,
        width=width or preset["width"],
        height=height or preset["height"],
        samples=samples or preset["samples"],
        engine=preset["engine"],
    )
    if not 200 <= spec.width <= 2000 or not 150 <= spec.height <= 2000:
        raise InvalidArgument(
            f"Render size {spec.width}x{spec.height} is outside 200..2000 x 150..2000",
            hint="Use the preset size, or pass width/height within those bounds.",
        )
    if not 1 <= spec.samples <= 512:
        raise InvalidArgument("samples must be between 1 and 512")
    return spec


def _parse_views(raw: str) -> tuple[str, ...]:
    names = tuple(
        name.strip().lower()
        for name in raw.replace(";", ",").replace(" ", ",").split(",")
        if name.strip()
    )
    unknown = [name for name in names if name not in VIEWS]
    if unknown or not names:
        raise InvalidArgument(
            f"Unknown render view(s): {', '.join(unknown) or raw!r}",
            hint="Use any of: " + ", ".join(VIEWS),
        )
    return tuple(dict.fromkeys(names))


def post_options(
    spec: RenderSpec,
    *,
    export: bool = True,
    import_stl: Path | None = None,
    save_blend: bool = True,
) -> dict[str, Any]:
    """The full options document consumed by ``blender_post.py``."""

    return {
        "export": export,
        "import_stl": str(import_stl) if import_stl else "",
        "save_blend": save_blend,
        "render": spec.options(),
    }


def parse_result(stdout: str) -> dict[str, Any] | None:
    """Return the last ``PRINT3D_BLENDER_RESULT`` object in ``stdout``, or None.

    Fake executables in tests and crashed runs simply print nothing; callers fall
    back to the exported STL in that case rather than failing the build.
    """

    for line in reversed(stdout.splitlines()):
        if line.startswith(RESULT_PREFIX):
            try:
                payload = json.loads(line[len(RESULT_PREFIX) :])
            except json.JSONDecodeError:
                return None
            return payload if isinstance(payload, dict) else None
    return None


def parse_version(stdout: str) -> str:
    """The Blender version reported by the preflight pass (``""`` if absent)."""

    for line in stdout.splitlines():
        if line.startswith(VERSION_PREFIX):
            try:
                payload = json.loads(line[len(VERSION_PREFIX) :])
            except json.JSONDecodeError:
                return ""
            return str(payload.get("version") or "")
    return ""


def parse_unsupported(stdout: str) -> dict[str, Any] | None:
    """The preflight refusal payload, when the running Blender is too old."""

    for line in stdout.splitlines():
        if line.startswith(UNSUPPORTED_PREFIX):
            try:
                payload = json.loads(line[len(UNSUPPORTED_PREFIX) :])
            except json.JSONDecodeError:
                return {"version": "", "required": "4.2", "missing": []}
            return payload if isinstance(payload, dict) else None
    return None


def version_tuple(text: str) -> tuple[int, int, int]:
    """``"5.3.0"`` -> ``(5, 3, 0)``; unparsable text -> ``(0, 0, 0)``."""

    parts: list[int] = []
    for chunk in text.split("."):
        digits = "".join(char for char in chunk if char.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple((parts + [0, 0, 0])[:3])  # type: ignore[return-value]


def gif_frames(frame_paths: list[Path]) -> list[Path]:
    """Frames a turntable render is made of, in numeric order, existing only."""

    def key(path: Path) -> int:
        digits = "".join(char for char in path.stem if char.isdigit())
        return int(digits) if digits else 0

    return sorted((path for path in frame_paths if path.is_file()), key=key)


def write_gif(frames: list[Path], target: Path, *, duration_ms: int = 120) -> bool:
    """Assemble the turntable frames into one GIF.  Best effort, never raises."""

    if len(frames) < 2:
        return False
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a hard dependency
        return False
    try:
        images = [Image.open(path).convert("RGBA") for path in frames]
        try:
            background = Image.new("RGBA", images[0].size, (24, 22, 28, 255))
            flattened = [
                Image.alpha_composite(background, image).convert("RGB") for image in images
            ]
            flattened[0].save(
                target,
                save_all=True,
                append_images=flattened[1:],
                duration=duration_ms,
                loop=0,
                optimize=True,
            )
        finally:
            for image in images:
                image.close()
    except (OSError, ValueError):
        return False
    return target.is_file() and target.stat().st_size > 0
