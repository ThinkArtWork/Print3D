"""Build a minimal .mcpb (MCP Bundle) archive.

The archive is a zip with a manifest and the Python source.  It is deliberately
not a self-contained binary: the host still needs Python 3.11+ and the package
dependencies, which the manifest documents.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .errors import InvalidArgument
from .jobs import sha256_file

PACKAGE_DIR = Path(__file__).resolve().parent


def _project_root() -> Path | None:
    """Return the source checkout root, or ``None`` for an installed wheel.

    A source checkout keeps the package in ``<root>/src/print3d``; a wheel
    installs it at ``<site-packages>/print3d`` where no ``pyproject.toml``
    exists next to ``src``.
    """

    candidate = PACKAGE_DIR.parents[1]
    if (candidate / "pyproject.toml").is_file() and (candidate / "src" / "print3d").is_dir():
        return candidate
    return None


PROJECT_ROOT = _project_root()
DEFAULT_OUT = (PROJECT_ROOT or Path.cwd()) / "dist" / f"print3d-{__version__}.mcpb"


def manifest() -> dict[str, Any]:
    return {
        "manifest_version": "0.3",
        "name": "print3d",
        "version": __version__,
        "description": (
            "Self-hosted 3D printing MCP server: parametric CAD, measurement, slicing "
            "and printer control."
        ),
        "author": {"name": "ThinkArtWork", "url": "https://github.com/ThinkArtWork/Print3D"},
        "server": {
            "type": "python",
            "entry_point": "src/print3d/bundle_entry.py",
            "mcp_config": {
                "command": "python3",
                "args": ["${__dirname}/src/print3d/bundle_entry.py"],
                "env": {"PYTHONPATH": "${__dirname}/src"},
            },
        },
    }


def _files() -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    if PROJECT_ROOT is not None:
        for name in ("pyproject.toml", "README.md", "README.en.md", "LICENSE", "NOTICE"):
            path = PROJECT_ROOT / name
            if path.is_file():
                files.append((path, name))
    # A wheel install only has the package directory; copy it into the bundle's
    # src/print3d tree.  In a source checkout this is the same tree, so the
    # archive layout stays compatible either way.
    for path in sorted(PACKAGE_DIR.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        files.append((path, "src/print3d/" + path.relative_to(PACKAGE_DIR).as_posix()))
    return files


def build_bundle(out: str | Path | None = None) -> dict[str, Any]:
    target = Path(out).expanduser() if out else DEFAULT_OUT
    if target.exists() and target.is_dir():
        raise InvalidArgument(f"{target} is a directory", hint="Pass a file path for --out.")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest(), indent=2) + "\n"
    files = _files()
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", payload)
        for path, name in files:
            archive.write(path, name)
    return {
        "ok": True,
        "writes_performed": True,
        "path": str(target),
        "bytes": target.stat().st_size,
        "sha256": sha256_file(target),
        "files": ["manifest.json", *(name for _, name in files)],
        "hint": "A .mcpb host still needs Python 3.11+ and the Print3D dependencies in "
        "that interpreter; run `print3d engines install build123d` for modelling.",
    }


__all__ = ["build_bundle", "manifest"]
