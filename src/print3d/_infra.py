"""Low-level JSON IO shared by the workspace, asset, job and lock stores."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .workspace import atomic_write_text


def write_json(path: Path, data: Any, *, mode: int = 0o600, sort_keys: bool = False) -> None:
    """Atomically write ``data`` as indented JSON with a trailing newline."""

    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=sort_keys) + "\n"
    atomic_write_text(path, text, mode=mode)
