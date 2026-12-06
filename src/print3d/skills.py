"""Install the bundled agent skill."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .errors import InvalidArgument, NotFound

SKILLS = ("print3d-design", "print3d-blender")
SKILLS_ROOT = Path(__file__).with_name("skills")


def skill_dir(name: str) -> Path:
    if name not in SKILLS:
        raise NotFound(
            f"unknown skill {name!r}",
            hint=f"Available skills: {', '.join(SKILLS)}.",
        )
    path = SKILLS_ROOT / name
    if not path.is_dir():
        raise NotFound(f"bundled skill {name!r} is missing from this installation")
    return path


def read_skill(name: str) -> dict[str, Any]:
    path = skill_dir(name) / "SKILL.md"
    return {
        "ok": True,
        "writes_performed": False,
        "name": name,
        "path": str(path),
        "content": path.read_text(encoding="utf-8"),
    }


def install_skill(name: str, dest: str | Path, *, force: bool = False) -> dict[str, Any]:
    source = skill_dir(name)
    root = Path(dest).expanduser()
    target = root / name
    if target.exists() and not force:
        raise InvalidArgument(
            f"{target} already exists",
            hint="Pass --force to replace it, or choose another --dest.",
            details={"target": str(target)},
        )
    root.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return {
        "ok": True,
        "writes_performed": True,
        "name": name,
        "target": str(target),
        "files": sorted(p.name for p in target.iterdir()),
        "hint": "Restart the agent or reload its skills so the new directory is picked up.",
    }


__all__ = ["SKILLS", "install_skill", "read_skill", "skill_dir"]
