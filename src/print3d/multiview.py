"""Pre-flight check that multi-view images show the same object.

Cloud multi-view generation is only as good as its inputs: unrelated pictures
produce a chimera, and the provider charges credits anyway.  Before a task is
submitted, each extra view is compared with the front view using two cheap,
local signals that survive rotation:

* silhouette overlap (IoU of the foreground masks, normalised to the bounding
  box) — the same object seen from another side keeps a related outline;
* colour histogram correlation of the foreground pixels — the same object keeps
  its palette under the same lighting.

No vision model is required and nothing leaves the machine.  This is a
screening check, not proof: it refuses obvious mismatches and asks for a human
look when the evidence is weak.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .images import validate_image_file
from .likeness import derive_mask

RESAMPLE = 96
RELATED = 0.45
"""Pairs at or above this score are accepted without comment."""

MISMATCH = 0.30
"""Pairs below this score are treated as unrelated pictures."""


def _foreground(path: Path, scratch: Path) -> tuple[np.ndarray | None, np.ndarray]:
    """Return (silhouette, rgb pixels) for one view; silhouette may be ``None``."""

    validate_image_file(
        path,
        hint="Resize the view image first; the pixel limit protects memory.",
        label=f"reference view {path.name!r}",
    )
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"))
    mask = None
    try:
        info = derive_mask(path, scratch / f"{path.stem}-mask.png")
        with Image.open(info["path"]) as stored:
            mask = np.asarray(stored.convert("L")) >= 128
    except (ValueError, OSError):
        mask = None
    return mask, rgb


def _normalised(mask: np.ndarray) -> np.ndarray | None:
    """Crop a silhouette to its bounding box and stretch it to a fixed grid."""

    rows, columns = np.nonzero(mask)
    if not rows.size:
        return None
    crop = mask[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
    scaled = Image.fromarray((crop * 255).astype(np.uint8), mode="L").resize(
        (RESAMPLE, RESAMPLE), Image.Resampling.NEAREST
    )
    return np.asarray(scaled) >= 128


def _histogram(rgb: np.ndarray, mask: np.ndarray | None) -> np.ndarray:
    pixels = rgb.reshape(-1, 3)
    if mask is not None and mask.shape == rgb.shape[:2]:
        selected = mask.reshape(-1)
        if selected.any():
            pixels = pixels[selected]
    quantized = (pixels // 32).astype(np.int32)  # 8 levels per channel
    index = quantized[:, 0] * 64 + quantized[:, 1] * 8 + quantized[:, 2]
    counts = np.bincount(index, minlength=512).astype(np.float64)
    total = counts.sum()
    return counts / total if total else counts


def _correlation(left: np.ndarray, right: np.ndarray) -> float:
    if not left.any() or not right.any():
        return 0.0
    left = left - left.mean()
    right = right - right.mean()
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator == 0.0:
        return 0.0
    return float(max(0.0, min(1.0, float(left @ right) / denominator)))


def _iou(left: np.ndarray, right: np.ndarray) -> float:
    union = int(np.logical_or(left, right).sum())
    if not union:
        return 0.0
    return int(np.logical_and(left, right).sum()) / union


def check_views(views: list[tuple[str, Path]]) -> dict[str, Any]:
    """Compare each view with the front view, cheapest first.

    Returns ``{"status": "consistent"|"uncertain"|"different"|"colours_only",
    "pairs": [...], "checked": n, "hint": ...}``.  ``colours_only`` means the
    silhouettes could not be separated, so only colour evidence was used.
    """

    if len(views) < 2:
        return {"status": "consistent", "pairs": [], "checked": len(views), "hint": None}
    front_name, front_path = views[0]
    pairs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="print3d-views-") as scratch_name:
        scratch = Path(scratch_name)
        front_mask, front_rgb = _foreground(front_path, scratch)
        front_silhouette = _normalised(front_mask) if front_mask is not None else None
        front_histogram = _histogram(front_rgb, front_mask)
        for view_name, view_path in views[1:]:
            mask, rgb = _foreground(view_path, scratch)
            silhouette = _normalised(mask) if mask is not None else None
            histogram = _histogram(rgb, mask)
            colour = _correlation(front_histogram, histogram)
            overlap = (
                _iou(front_silhouette, silhouette)
                if front_silhouette is not None and silhouette is not None
                else None
            )
            if overlap is None:
                score = colour
                basis = "colour"
            else:
                score = 0.65 * overlap + 0.35 * colour
                basis = "silhouette+colour"
            pairs.append(
                {
                    "a": front_name,
                    "b": view_name,
                    "iou": None if overlap is None else round(overlap, 4),
                    "colour": round(colour, 4),
                    "score": round(score, 4),
                    "basis": basis,
                }
            )
    if not pairs:
        return {"status": "consistent", "pairs": [], "checked": len(views), "hint": None}
    silhouettes = [pair["iou"] is not None for pair in pairs]
    status = "consistent"
    worst = min(pair["score"] for pair in pairs)
    if not any(silhouettes):
        # Colour alone is weak evidence, so a busy background can never block a
        # submission; the report says so instead.
        status = "colours_only"
    elif worst < MISMATCH:
        status = "different"
    elif worst < RELATED:
        status = "uncertain"
    hint = None
    if status == "different":
        hint = (
            "Some views do not look like the same object from another angle. "
            "Use one object, the same lighting, and a plain background; the "
            "front view is required."
        )
    elif status == "uncertain":
        hint = (
            "Cross-view similarity is low; double-check that every picture is the "
            "same object before spending provider credits."
        )
    elif status == "colours_only":
        hint = (
            "Silhouettes could not be separated, so only colours were compared. "
            "Use a plain background for a stronger check."
        )
        if worst < MISMATCH:
            hint = (
                "Silhouettes could not be separated and the colours differ too. "
                "Check that every picture shows the same object."
            )
    return {
        "status": status,
        "pairs": pairs,
        "checked": len(views),
        "worst": round(worst, 4),
        "hint": hint,
    }


REFERENCE_VIEWS = ("front", "left", "back", "right")
"""View labels accepted for reference pictures on the local routes.

The cloud adapters use the same labels (``MULTIVIEW_SLOTS``); keeping one
vocabulary means a user can take the pictures from ``generate`` and hand the
same files to ``model_write`` or ``blender_scene``.
"""


def normalise_views(
    images: Any,
    *,
    slots: tuple[str, ...] = REFERENCE_VIEWS,
    minimum: int = 1,
    front_required: bool = True,
) -> list[tuple[str, str]]:
    """Validate ``images=[...]`` and return ``[(view, path), ...]``.

    Accepts plain paths (positional: front, left, back, right) or
    ``{"view": ..., "path": ...}`` objects, exactly like the cloud route.  Paths
    are returned as given; the caller resolves them in its own workspace and
    checks the file itself.
    """

    if not isinstance(images, list) or not images:
        raise ValueError("images must be a non-empty list of views")
    if len(images) < minimum:
        raise ValueError(f"images needs at least {minimum} view(s)")
    if len(images) > len(slots):
        raise ValueError(f"images takes at most {len(slots)} views: {', '.join(slots)}")
    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(images):
        if isinstance(item, dict):
            view = str(item.get("view") or "").strip().lower()
            raw = item.get("path") or item.get("image")
            if not view:
                raise ValueError("Each {view, path} entry needs a view name")
            if view not in slots:
                raise ValueError(f"Unknown view {view!r}; use {', '.join(slots)}")
            if not raw:
                raise ValueError(f"View {view!r} has no path")
            raw_path = str(raw)
        elif isinstance(item, (str, Path)):
            view = slots[index] if index < len(slots) else ""
            raw_path = str(item)
        else:
            raise ValueError("Each view must be a path or a {view, path} object")
        if view in seen:
            raise ValueError(f"View {view!r} was given twice")
        seen.add(view)
        ordered.append((view, raw_path))
    if front_required and "front" not in seen:
        raise ValueError('A front view is required; name it {"view": "front", ...} or put it first')
    return ordered
