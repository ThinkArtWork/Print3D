"""Refuse an unsupported Blender before the user's scene script runs.

Print3D appends this file as the first ``--python`` of the Blender process.  It
checks the running build against the operator Print3D depends on
(``wm.stl_export``, C++ STL I/O since Blender 4.0) and the minimum version the
render/export pass is tested against.  Failing here is cheap: the scene script
and the render setup never start, and the host turns the marker below into a
``blender_too_old`` error instead of a confusing traceback.

Blender exits with status 2 when the build is unsupported, so a non-zero exit on
its own still means "do not trust the result".
"""

from __future__ import annotations

import json

import bpy

REQUIRED = (4, 2)
VERSION_PREFIX = "PRINT3D_BLENDER_VERSION "
UNSUPPORTED_PREFIX = "PRINT3D_BLENDER_UNSUPPORTED "


def clear_scene() -> None:
    """Start every run from an empty scene.

    ``--factory-startup`` loads Blender's default cube, camera and light; a
    generated part must not inherit them (the cube would be exported too).
    """

    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def enable_cycles() -> None:
    """Make Cycles available for rendering; harmless when it is already on."""

    try:
        import addon_utils

        addon_utils.enable("cycles", default_set=False, persistent=False)
    except Exception:  # noqa: BLE001 - a missing Cycles addon only disables render
        pass


def main() -> None:
    version = tuple(int(part) for part in bpy.app.version[:3])
    missing = [name for name in ("stl_export",) if not hasattr(bpy.ops.wm, name)]
    if version < REQUIRED or missing:
        print(
            UNSUPPORTED_PREFIX
            + json.dumps(
                {
                    "version": bpy.app.version_string,
                    "required": ".".join(str(part) for part in REQUIRED),
                    "missing": missing,
                }
            )
        )
        raise SystemExit(2)
    clear_scene()
    enable_cycles()
    print(VERSION_PREFIX + json.dumps({"version": bpy.app.version_string}))


main()
