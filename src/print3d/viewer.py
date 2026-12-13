"""Self-contained interactive 3D viewer for built revisions.

The output is a single HTML file with the geometry embedded as base64 float
arrays, so it works from ``file://`` without a server, CDN or any third-party
JavaScript. It is a viewing aid only: all modelling and printing stays behind
the MCP tools.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import shutil
from datetime import UTC, datetime
from html import escape
from pathlib import Path

import numpy as np

from .mesh import mesh_volume
from .preview import load_stl

MAX_VIEW_TRIANGLES = 400_000
VIEWER_FILE = "viewer.html"
_TEMPLATE = Path(__file__).with_name("viewer_template.html").read_text(encoding="utf-8")


def _write_document(target: Path, html: str) -> None:
    """Write generated HTML as UTF-8 with LF endings.

    A viewer must be byte-identical on every platform: the reported ``bytes`` is
    ``len(html.encode("utf-8"))``, which counts LF only, while a text-mode write
    on Windows would turn every LF into CRLF and inflate the file.
    """

    target.write_text(html, encoding="utf-8", newline="\n")


def _publish(target: Path, html: str, *, name: str, title: str) -> dict:
    """Write a viewer document, refresh its alias and return the common fields."""
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_document(target, html)
    target.chmod(0o644)
    alias = link_viewer_alias(target.parent, name=name or title, asset_id="")
    return {"path": target, "alias_path": alias, "bytes": len(html.encode("utf-8"))}


def viewer_alias_name(name: str, asset_id: str = "") -> str:
    """Return a human-readable viewer filename derived from the model name."""

    raw = (name or asset_id or "model").strip()
    stem = re.sub(r"[^\w.-]+", "-", raw, flags=re.UNICODE).strip("-._")
    stem = stem[:60].strip("-._") or "model"
    alias = f"{stem}-viewer.html"
    return VIEWER_FILE if alias == VIEWER_FILE else alias


def link_viewer_alias(directory: str | Path, *, name: str, asset_id: str = "") -> Path:
    """Expose ``viewer.html`` under a model-specific name for browser tabs.

    The canonical file stays in place for API and test compatibility.  A hard
    link avoids duplicating the (potentially large) self-contained document;
    filesystems that reject hard links fall back to a copy.
    """

    canonical = Path(directory) / VIEWER_FILE
    alias = canonical.with_name(viewer_alias_name(name, asset_id))
    if alias == canonical:
        return canonical
    try:
        if alias.exists() or alias.is_symlink():
            alias.unlink()
        os.link(canonical, alias)
    except OSError:
        shutil.copyfile(canonical, alias)
    with contextlib.suppress(OSError):
        alias.chmod(0o644)
    return alias


def viewer_alias_path(directory: str | Path, *, name: str, asset_id: str = "") -> Path:
    """Prefer the named viewer when it exists, else the canonical one."""

    canonical = Path(directory) / VIEWER_FILE
    alias = canonical.with_name(viewer_alias_name(name, asset_id))
    return alias if alias.is_file() else canonical


def _encode(values: np.ndarray) -> str:
    array = np.ascontiguousarray(values, dtype="<f4")
    return base64.b64encode(array.tobytes()).decode("ascii")


def _face_normals(triangles: np.ndarray) -> np.ndarray:
    edges1 = triangles[:, 1] - triangles[:, 0]
    edges2 = triangles[:, 2] - triangles[:, 0]
    normals = np.cross(edges1, edges2)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    safe = np.where(lengths > 1e-12, lengths, 1.0)
    normals = normals / safe
    degenerate = (lengths <= 1e-12).reshape(-1)
    if degenerate.any():
        normals[degenerate] = (0.0, 0.0, 1.0)
    return normals


def _mesh_entry(
    triangles: np.ndarray,
    *,
    revision: str,
    label: str = "",
    created_at: str = "",
    volume_mm3: float | None = None,
    stl: str = "model.stl",
) -> dict:
    """Describe one mesh as an embeddable revision entry."""

    triangles = np.asarray(triangles, dtype=np.float64)
    if triangles.ndim != 3 or triangles.shape[1:] != (3, 3) or not len(triangles):
        raise ValueError("the mesh contains no triangles")

    vertices = triangles.reshape(-1, 3)
    low = vertices.min(axis=0)
    high = vertices.max(axis=0)
    extent = np.maximum(high - low, 1e-9)
    center = (low + high) / 2.0
    normals = np.repeat(_face_normals(triangles), 3, axis=0)
    volume = float(volume_mm3) if volume_mm3 is not None else mesh_volume(triangles)
    return {
        "revision": revision,
        "label": label or revision,
        "created_at": created_at,
        "triangles": int(len(triangles)),
        "bbox_mm": [round(float(value), 3) for value in extent],
        "center_mm": [round(float(value), 4) for value in center],
        "volume_cm3": round(volume / 1000.0, 3),
        "pos": _encode(triangles.reshape(-1)),
        "nrm": _encode(normals.reshape(-1)),
        "stl": stl,
    }


def entries_within_budget(
    entries: list[dict],
    *,
    max_triangles: int | None = None,
    selected: str = "",
) -> list[dict]:
    """Keep the newest revisions that fit the viewer triangle budget.

    The viewer embeds every revision's geometry, so a long history can exceed
    :data:`MAX_VIEW_TRIANGLES` even when each revision is small.  Prefer the
    selected revision when it fits, then the newest revisions, and return the
    subset in manifest order.  An empty list means even the newest revision
    alone is too heavy to embed.
    """

    limit = MAX_VIEW_TRIANGLES if max_triangles is None else max_triangles
    if not entries:
        return []
    by_revision = {str(entry.get("revision") or ""): entry for entry in entries}
    chosen: list[dict] = []
    chosen_revisions: set[str] = set()
    budget = limit
    picked = by_revision.get(selected)
    if picked is not None and int(picked["triangles"]) <= budget:
        chosen.append(picked)
        chosen_revisions.add(str(picked.get("revision") or ""))
        budget -= int(picked["triangles"])
    for entry in reversed(entries):
        revision = str(entry.get("revision") or "")
        if revision in chosen_revisions:
            continue
        triangles = int(entry["triangles"])
        if triangles <= budget:
            chosen.append(entry)
            chosen_revisions.add(revision)
            budget -= triangles
    order = {str(entry.get("revision") or ""): index for index, entry in enumerate(entries)}
    return sorted(chosen, key=lambda entry: order[str(entry.get("revision") or "")])


def collection_html(
    entries: list[dict],
    *,
    title: str,
    subtitle: str,
    name: str = "",
    selected: str = "",
) -> str:
    """Render one or more revisions into a single document with a version picker."""

    if not entries:
        raise ValueError("the mesh contains no triangles")
    total = sum(int(entry["triangles"]) for entry in entries)
    if total > MAX_VIEW_TRIANGLES:
        raise ValueError(
            f"the model has {total:,} triangles across {len(entries)} revision(s); "
            f"the interactive viewer supports at most {MAX_VIEW_TRIANGLES:,}"
        )

    chosen = next((entry for entry in entries if entry["revision"] == selected), entries[-1])
    meta = {
        "name": name or title,
        "revision": chosen["revision"],
        "triangles": chosen["triangles"],
        "bbox_mm": chosen["bbox_mm"],
        "center_mm": chosen["center_mm"],
        "volume_cm3": chosen["volume_cm3"],
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%SZ"),
        "revisions": entries,
    }
    replacements = {
        "__TITLE__": escape(title),
        "__SUBTITLE__": escape(subtitle),
        "__META_JSON__": json.dumps(meta, ensure_ascii=False).replace("<", "\\u003c"),
    }
    html = _TEMPLATE
    for key, value in replacements.items():
        html = html.replace(key, value)
    return html


def viewer_html(
    triangles: np.ndarray,
    *,
    title: str,
    subtitle: str,
    revision: str,
    name: str = "",
    volume_mm3: float | None = None,
) -> str:
    """Render one revision to a standalone HTML document."""

    entry = _mesh_entry(
        triangles,
        revision=revision,
        volume_mm3=volume_mm3,
    )
    total = int(entry["triangles"])
    if total > MAX_VIEW_TRIANGLES:
        raise ValueError(
            f"the mesh has {total:,} triangles; the interactive viewer "
            f"supports at most {MAX_VIEW_TRIANGLES:,}"
        )
    return collection_html([entry], title=title, subtitle=subtitle, name=name)


def entry_from_stl(
    stl_path: str | Path,
    *,
    revision: str,
    label: str = "",
    created_at: str = "",
    volume_mm3: float | None = None,
    stl: str = "model.stl",
) -> dict:
    """Load one revision's STL and turn it into a viewer entry."""

    triangles = load_stl(stl_path)
    return _mesh_entry(
        triangles,
        revision=revision,
        label=label,
        created_at=created_at,
        volume_mm3=volume_mm3,
        stl=stl,
    )


def write_legacy_redirect(directory: str | Path, *, title: str = "") -> Path:
    """Replace a per-revision viewer with a redirect to the asset-level viewer."""

    target = Path(directory) / VIEWER_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    label = escape(title or "3D viewer")
    html = (
        "<!doctype html>\n"
        '<html lang="zh-CN"><head><meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{label}</title>\n"
        '<meta http-equiv="refresh" content="0; url=../viewer.html">\n'
        "<style>body{background:#141517;color:#e8e9ea;font:14px/1.6 -apple-system,"
        "BlinkMacSystemFont,'Segoe UI',sans-serif;display:grid;place-items:center;"
        "min-height:100vh;margin:0}a{color:#e8845a}</style></head>\n"
        f'<body><p>查看器已合并到资产目录：<a href="../viewer.html">{label}</a></p>'
        "</body></html>\n"
    )
    _write_document(target, html)

    target.chmod(0o644)
    return target


def write_collection_viewer(
    directory: str | Path,
    entries: list[dict],
    *,
    title: str,
    subtitle: str = "",
    name: str = "",
    selected: str = "",
) -> dict:
    """Write a combined, version-switchable viewer into ``directory``."""

    for entry in entries:
        entry["stl"] = f"{entry['revision']}/model.stl"
    html = collection_html(
        entries,
        title=title,
        subtitle=subtitle or f"{len(entries)} revision(s) · interactive 3D",
        name=name,
        selected=selected,
    )
    target = Path(directory) / VIEWER_FILE
    result = _publish(target, html, name=name, title=title)
    result["triangles"] = sum(int(entry["triangles"]) for entry in entries)
    result["revisions"] = [entry["revision"] for entry in entries]
    return result


def write_viewer(
    stl_path: str | Path,
    *,
    out_path: str | Path | None = None,
    title: str,
    subtitle: str,
    revision: str,
    name: str = "",
    volume_mm3: float | None = None,
) -> dict:
    """Write the viewer next to the STL (or to ``out_path``) and describe it."""

    stl_path = Path(stl_path)
    triangles = load_stl(stl_path)
    html = viewer_html(
        triangles,
        title=title,
        subtitle=subtitle,
        revision=revision,
        name=name,
        volume_mm3=volume_mm3,
    )
    target = Path(out_path) if out_path else stl_path.with_name(VIEWER_FILE)
    result = _publish(target, html, name=name, title=title)
    result["triangles"] = int(len(triangles))
    return result
