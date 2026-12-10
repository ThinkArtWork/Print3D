"""Advisory two-dimensional silhouette likeness.

This is deliberately a *view-level* signal, not a 3D ground truth.  It compares
one orthogonal render of the built STL with a user-supplied reference mask:

* with ``mm_per_px`` the comparison preserves physical scale;
* without it the model is normalised to the reference bounding box and only
  shape similarity is measured (marked ``shape_only``);
* the declared view's IoU is always reported as-is, and the best rotation or
  mirror is a separate diagnostic (it must never replace the declared IoU).

The thresholds are starting points, not calibrated acceptance limits.  The
result is advisory and is never wired into slicing or printing automatically.

The silhouette evidence model and selected diagnostics were developed with
reference to mfranzon/print3d (MIT), revision
392618250977311771607bb3dd854aa89cdae1bf.  See the repository NOTICE for the
upstream copyright and license.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .errors import Print3DError
from .images import validate_image_file
from .preview import _basis, load_stl

DEFAULT_IOU_WARN = 0.90
DEFAULT_IOU_ERROR = 0.80
POSE_MARGIN = 0.05
MAX_MASK_SIDE = 4096
MAX_PANEL = 420
BACKGROUND = (33, 37, 43)
TEXT = (232, 236, 242)
REF_COLOUR = np.array([76, 132, 214], dtype=np.uint8)
MODEL_COLOUR = np.array([232, 136, 58], dtype=np.uint8)
OVERLAP_COLOUR = np.array([100, 196, 132], dtype=np.uint8)


def load_mask(path: str | Path) -> dict[str, Any]:
    """Load a binary object mask.

    White/opaque pixels are the object.  If the border is mostly white the mask
    is inverted automatically, so both "black object on white" and the usual
    alpha mask work.  Holes inside the object are preserved.
    """

    path = Path(path)
    try:
        with Image.open(path) as image:
            image.load()
            has_alpha = image.mode in {"RGBA", "LA"} or "transparency" in image.info
            alpha = np.asarray(image.convert("RGBA").getchannel("A")) if has_alpha else None
            grey = np.asarray(image.convert("L"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read mask {path.name}: {exc}") from exc
    if alpha is not None and not np.all(alpha == 255):
        mask = alpha >= 128
        source = "alpha"
        inverted = False
    else:
        raw = grey >= 128
        border = np.concatenate([raw[0, :], raw[-1, :], raw[:, 0], raw[:, -1]])
        inverted = bool(border.mean() > 0.5)
        mask = ~raw if inverted else raw
        source = "luminance"
    height, width = mask.shape
    if width < 8 or height < 8:
        raise ValueError("mask must be at least 8 x 8 pixels")
    if mask.all():
        raise ValueError("mask selects the whole image; no background is left")
    if not mask.any():
        raise ValueError("mask is empty; white/opaque pixels must mark the object")
    return {
        "mask": mask,
        "width": width,
        "height": height,
        "source": source,
        "inverted": inverted,
    }


def _runs(mask: np.ndarray) -> list[tuple[int, int, int]]:
    """Horizontal runs of True as (row, start, end), end exclusive."""

    rows, cols = np.nonzero(mask)
    if not rows.size:
        return []
    runs: list[tuple[int, int, int]] = []
    order = np.lexsort((cols, rows))
    rows = rows[order]
    cols = cols[order]
    start = previous_row = int(rows[0])
    start_col = previous_col = int(cols[0])
    for row, col in zip(rows[1:], cols[1:], strict=False):
        row = int(row)
        col = int(col)
        if row == previous_row and col == previous_col + 1:
            previous_col = col
            continue
        runs.append((start, start_col, previous_col + 1))
        start, previous_row = row, row
        start_col, previous_col = col, col
    runs.append((start, start_col, previous_col + 1))
    return runs


def _largest_component(mask: np.ndarray) -> np.ndarray:
    """Keep only the biggest 4-connected blob; drops background clutter."""

    runs = _runs(mask)
    if not runs:
        return mask
    parent = list(range(len(runs)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    by_row: dict[int, list[int]] = {}
    for index, (row, _start, _end) in enumerate(runs):
        by_row.setdefault(row, []).append(index)
    for row, indexes in by_row.items():
        previous = by_row.get(row - 1, [])
        for index in indexes:
            _, start, end = runs[index]
            for other in previous:
                _, other_start, other_end = runs[other]
                if start < other_end and other_start < end:
                    left, right = find(index), find(other)
                    if left != right:
                        parent[max(left, right)] = min(left, right)
    totals: dict[int, int] = {}
    for index, (_row, start, end) in enumerate(runs):
        root = find(index)
        totals[root] = totals.get(root, 0) + (end - start)
    best = max(totals, key=totals.get)
    kept = np.zeros_like(mask)
    for index, (row, start, end) in enumerate(runs):
        if find(index) == best:
            kept[row, start:end] = True
    return kept


def _otsu(values: np.ndarray) -> float:
    """Otsu threshold over a positive-valued array.

    Only populated histogram bins are considered, and the cut is placed midway
    between the chosen bin and the next populated one.  A plain bimodal picture
    (background vs object) has most bins empty, so taking ``argmax`` over all
    256 bins would break the tie at zero; this keeps the cut between the two
    peaks instead.
    """

    flat = values.reshape(-1)
    flat = flat[np.isfinite(flat)]
    if not flat.size:
        return 0.0
    low = float(flat.min())
    high = float(flat.max())
    if high - low < 1e-6:
        return 0.0
    hist, edges = np.histogram(flat, bins=256, range=(low, high + 1e-6))
    centers = (edges[:-1] + edges[1:]) / 2.0
    populated = np.flatnonzero(hist)
    if populated.size < 2:
        return 0.0
    weights = np.cumsum(hist[populated]).astype(np.float64)
    means = np.cumsum(hist[populated] * centers[populated]).astype(np.float64)
    total = hist.sum()
    denominator = weights * (total - weights)
    denominator[denominator == 0] = np.inf
    between = (means[-1] * weights / total - means) ** 2 / denominator
    best = int(populated[int(np.argmax(between))])
    following = populated[populated > best]
    if following.size:
        return float((centers[best] + centers[int(following[0])]) / 2.0)
    return float(centers[best])


def derive_mask(
    image_path: str | Path,
    out_path: str | Path | None = None,
    *,
    max_side: int = 384,
) -> dict[str, Any]:
    """Best-effort silhouette mask from a reference photo or render.

    Alpha wins when the file has transparency.  Otherwise the background is
    estimated from the border pixels, colours are separated by RGB distance from
    that background with an Otsu threshold, and only the largest connected blob
    is kept.  The mask is written as a black/white PNG (white = object) so it
    can be fed to :func:`load_mask` unchanged.  Raises ``ValueError`` when the
    picture cannot yield a silhouette, with the reason in the message.
    """

    try:
        path = validate_image_file(
            image_path,
            hint="Resize the image first; the pixel limit protects memory.",
            label="reference image",
        )
    except Print3DError as exc:
        raise ValueError(str(exc)) from exc
    try:
        with Image.open(path) as image:
            image.load()
            rgba = np.asarray(image.convert("RGBA"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read reference image {path.name}: {exc}") from exc
    original_height, original_width = rgba.shape[:2]
    alpha = rgba[..., 3]
    method = ""
    threshold = 0.0
    if alpha.min() < 255 and alpha.mean() < 255:
        mask = alpha >= 128
        method = "alpha"
    else:
        rgb = rgba[..., :3].astype(np.float32)
        height, width = rgb.shape[:2]
        scale = min(1.0, max_side / max(height, width))
        if scale < 1.0:
            small = Image.fromarray(rgb.astype(np.uint8), mode="RGB").resize(
                (max(8, int(width * scale)), max(8, int(height * scale))),
                Image.Resampling.BILINEAR,
            )
            rgb = np.asarray(small).astype(np.float32)
        border = np.concatenate([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]], axis=0)
        background = np.median(border, axis=0)
        distance = np.linalg.norm(rgb - background, axis=2)
        threshold = _otsu(distance)
        if float(distance.max()) < 8.0 or threshold <= 0.0:
            raise ValueError(
                "the background and the object are too close in colour for a "
                "silhouette; use a plain-background picture or supply mask="
            )
        mask = distance > threshold
        method = "background"
    if not mask.any():
        raise ValueError("no object was found in the picture; supply mask= instead")
    coverage = float(mask.mean())
    if coverage < 0.005:
        raise ValueError(
            f"the detected object covers only {coverage:.1%} of the picture; supply mask= instead"
        )
    mask = _largest_component(mask)
    if mask.shape != (original_height, original_width):
        restored = Image.fromarray((mask * 255).astype(np.uint8), mode="L").resize(
            (original_width, original_height), Image.Resampling.NEAREST
        )
        mask = np.asarray(restored) >= 128
    coverage = float(mask.mean())
    if coverage > 0.98:
        raise ValueError(
            "the detected object nearly fills the picture, so the background "
            "could not be separated; supply mask= instead"
        )
    output = Path(out_path) if out_path else path.with_name(path.stem + "-mask.png")
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray((mask * 255).astype(np.uint8), mode="L").save(output)
    return {
        "path": output,
        "method": method,
        "coverage": round(coverage, 4),
        "threshold": round(threshold, 2),
    }


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int]:
    rows = np.where(mask.any(axis=1))[0]
    columns = np.where(mask.any(axis=0))[0]
    return int(columns[0]), int(rows[0]), int(columns[-1] + 1), int(rows[-1] + 1)


def _crop(mask: np.ndarray) -> np.ndarray:
    left, top, right, bottom = _bbox(mask)
    return mask[top:bottom, left:right]


def _fit(mask: np.ndarray, size: int) -> np.ndarray:
    """Aspect-preserving fit into a square canvas (letterboxed)."""

    crop = _crop(mask)
    height, width = crop.shape
    factor = min(size / max(width, 1), size / max(height, 1))
    target_w = max(1, int(round(width * factor)))
    target_h = max(1, int(round(height * factor)))
    resized = Image.fromarray((crop * 255).astype(np.uint8), mode="L").resize(
        (target_w, target_h), Image.Resampling.NEAREST
    )
    canvas = np.zeros((size, size), dtype=bool)
    left = (size - target_w) // 2
    top = (size - target_h) // 2
    canvas[top : top + target_h, left : left + target_w] = np.asarray(resized) >= 128
    return canvas


def _iou(left: np.ndarray, right: np.ndarray) -> float:
    union = np.logical_or(left, right).sum()
    if not union:
        return 0.0
    return float(np.logical_and(left, right).sum() / union)


def _project(
    triangles: np.ndarray,
    view: str,
    scale: float,
    *,
    max_side: int = MAX_MASK_SIDE,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Rasterise the union of projected triangles into a tight mask."""

    right, up, _forward = _basis(_directions()[view])
    vertices = triangles.reshape(-1, 3)
    x = vertices @ right
    y = vertices @ up
    width_mm = float(x.max() - x.min())
    height_mm = float(y.max() - y.min())
    if width_mm <= 0 or height_mm <= 0:
        raise ValueError("the model projects to zero size in this view")
    requested = scale
    limited = False
    if (width_mm * scale) + 8 > max_side or (height_mm * scale) + 8 > max_side:
        scale = max_side / max(width_mm, height_mm)
        limited = True

    width = max(8, int(math.ceil(width_mm * scale)) + 8)
    height = max(8, int(math.ceil(height_mm * scale)) + 8)
    min_x = float(x.min())
    min_y = float(y.min())
    canvas = np.zeros((height, width), dtype=bool)

    projected = np.stack([x, y], axis=1).reshape(-1, 3, 2)
    for triangle in projected:
        sx = (triangle[:, 0] - min_x) * scale + 3.5
        sy = height - 3.5 - (triangle[:, 1] - min_y) * scale
        x0, x1, x2 = sx
        y0, y1, y2 = sy
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area) < 1e-9:
            continue
        min_col = max(int(math.floor(min(x0, x1, x2))), 0)
        max_col = min(int(math.ceil(max(x0, x1, x2))), width - 1)
        min_row = max(int(math.floor(min(y0, y1, y2))), 0)
        max_row = min(int(math.ceil(max(y0, y1, y2))), height - 1)
        if min_col > max_col or min_row > max_row:
            continue
        xs = np.arange(min_col, max_col + 1) + 0.5
        ys = np.arange(min_row, max_row + 1) + 0.5
        grid_x, grid_y = np.meshgrid(xs, ys)
        w0 = ((x1 - grid_x) * (y2 - grid_y) - (x2 - grid_x) * (y1 - grid_y)) / area
        w1 = ((x2 - grid_x) * (y0 - grid_y) - (x0 - grid_x) * (y2 - grid_y)) / area
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
        canvas[min_row : max_row + 1, min_col : max_col + 1] |= inside
    return _crop(canvas), {
        "scale_px_per_mm": round(scale, 6),
        "scale_limited": limited,
        "requested_scale_px_per_mm": round(requested, 6),
    }


LIKENESS_VIEWS = ("front", "left", "back", "right", "top", "bottom", "iso")
"""Views ``compare`` can project; keep in sync with ``_directions``."""


def _directions() -> dict[str, tuple[float, float, float]]:
    # Keep this list local so the comparison can run without an image tile
    # renderer; the vectors match preview.VIEW_DIRECTIONS.
    return {
        "iso": (1.0, -1.0, 0.8),
        "front": (0.0, -1.0, 0.0),
        "top": (0.0, 0.0, 1.0),
        "bottom": (0.0, 0.0, -1.0),
        "right": (1.0, 0.0, 0.0),
        "left": (-1.0, 0.0, 0.0),
        "back": (0.0, 1.0, 0.0),
    }


def _place_physical(model: np.ndarray, reference: np.ndarray) -> tuple[np.ndarray, bool]:
    """Place a physically scaled model at the reference object's bbox centre."""

    canvas = np.zeros_like(reference)
    left, top, right, bottom = _bbox(reference)
    ref_cx = (left + right) / 2.0
    ref_cy = (top + bottom) / 2.0
    mh, mw = model.shape
    x0 = int(round(ref_cx - mw / 2.0))
    y0 = int(round(ref_cy - mh / 2.0))
    clipped = x0 < 0 or y0 < 0 or x0 + mw > reference.shape[1] or y0 + mh > reference.shape[0]
    sx0 = max(0, x0)
    sy0 = max(0, y0)
    sx1 = min(reference.shape[1], x0 + mw)
    sy1 = min(reference.shape[0], y0 + mh)
    if sx1 <= sx0 or sy1 <= sy0:
        return canvas, True
    canvas[sy0:sy1, sx0:sx1] = model[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0]
    return canvas, clipped


def _place_shape(model: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """Scale and centre a normalised model inside the reference bbox."""

    canvas = np.zeros_like(reference)
    left, top, right, bottom = _bbox(reference)
    target_w = max(1, right - left)
    target_h = max(1, bottom - top)
    mh, mw = model.shape
    factor = min(target_w / max(mw, 1), target_h / max(mh, 1))
    width = max(1, int(round(mw * factor)))
    height = max(1, int(round(mh * factor)))
    resized = Image.fromarray((model * 255).astype(np.uint8), mode="L").resize(
        (width, height), Image.Resampling.NEAREST
    )
    x0 = left + (target_w - width) // 2
    y0 = top + (target_h - height) // 2
    canvas[y0 : y0 + height, x0 : x0 + width] = np.asarray(resized) >= 128
    return canvas


def _pose_diagnostic(reference: np.ndarray, model: np.ndarray) -> dict[str, Any]:
    size = 256
    ref = _fit(reference, size)
    base = _fit(model, size)
    declared = _iou(ref, base)
    candidates: list[dict[str, Any]] = []
    for turns, degrees in ((0, 0), (1, 90), (2, 180), (3, 270)):
        rotated = np.rot90(base, turns)
        for mirrored in (False, True):
            candidate = np.fliplr(rotated) if mirrored else rotated
            candidates.append(
                {
                    "rotation_deg": degrees,
                    "mirrored": mirrored,
                    "iou": round(_iou(ref, candidate), 4),
                }
            )
    best = max(candidates, key=lambda item: item["iou"])
    better: str | None = None
    if best["iou"] > declared + POSE_MARGIN:
        if best["rotation_deg"] == 0 and best["mirrored"]:
            better = "mirror the model in this view"
        else:
            direction = "counter-clockwise" if best["rotation_deg"] else "clockwise"
            suffix = " and mirror it" if best["mirrored"] else ""
            better = f"rotate the model {best['rotation_deg']}° {direction}{suffix}"
    return {
        "declared_iou_normalised": round(declared, 4),
        "best": best,
        "better_pose": better,
    }


def _mask_rgb(mask: np.ndarray, colour: np.ndarray) -> Image.Image:
    rgb = np.empty((*mask.shape, 3), dtype=np.uint8)
    rgb[:] = BACKGROUND
    rgb[mask] = colour
    return Image.fromarray(rgb, mode="RGB")


def _overlay(
    reference: np.ndarray,
    model: np.ndarray,
    *,
    iou: float,
    view: str,
) -> bytes:
    overlap = reference & model
    rgb = np.empty((*reference.shape, 3), dtype=np.uint8)
    rgb[:] = BACKGROUND
    rgb[reference] = REF_COLOUR
    rgb[model] = MODEL_COLOUR
    rgb[overlap] = OVERLAP_COLOUR
    panels = [
        ("REFERENCE MASK", _mask_rgb(reference, REF_COLOUR)),
        ("MODEL RENDER", _mask_rgb(model, MODEL_COLOUR)),
        (f"OVERLAP  IoU {iou:.3f}  view={view}", Image.fromarray(rgb, mode="RGB")),
    ]
    prepared: list[tuple[str, Image.Image]] = []
    for label, panel in panels:
        panel = panel.copy()
        panel.thumbnail((MAX_PANEL, MAX_PANEL), Image.Resampling.LANCZOS)
        prepared.append((label, panel))
    width = sum(panel.width for _, panel in prepared) + 12 * (len(prepared) + 1)
    height = max(panel.height for _, panel in prepared) + 40
    canvas = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(canvas)
    x = 12
    for label, panel in prepared:
        canvas.paste(panel, (x, 32))
        draw.text((x, 12), label, fill=TEXT)
        x += panel.width + 12
    return _png(canvas)


def _png(image: Image.Image) -> bytes:
    import io

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def compare(
    stl_path: str | Path,
    mask_path: str | Path,
    *,
    view: str = "front",
    mm_per_px: float = 0.0,
    iou_warn: float = DEFAULT_IOU_WARN,
    iou_error: float = DEFAULT_IOU_ERROR,
) -> dict[str, Any]:
    """Compare one model view with a reference mask.

    ``severity`` is advisory.  ``better_pose`` is a diagnostic only; the
    top-level IoU stays the IoU of the declared view.
    """

    if view not in _directions():
        raise ValueError(f"unknown view: {view}")
    if not 0.0 <= iou_error <= iou_warn <= 1.0:
        raise ValueError("require 0 <= iou_error <= iou_warn <= 1")
    if mm_per_px < 0:
        raise ValueError("mm_per_px must be zero or greater")

    reference_info = load_mask(mask_path)
    reference = reference_info["mask"]
    triangles = load_stl(stl_path)
    warnings: list[str] = []
    if reference_info["inverted"]:
        warnings.append("mask was inverted automatically because its border was mostly white")

    physical = mm_per_px > 0
    if physical:
        model, projection = _project(triangles, view, 1.0 / mm_per_px)
        aligned, clipped = _place_physical(model, reference)
        if clipped:
            warnings.append("model exceeds the reference frame at the declared mm_per_px")
        scale_mode = "physical"
    else:
        model, projection = _project(triangles, view, 1.0)
        aligned = _place_shape(model, reference)
        clipped = False
        warnings.append("mm_per_px not supplied: comparison is shape-only, not to scale")
        scale_mode = "shape_only"
    if projection["scale_limited"]:
        warnings.append("render resolution was capped; reduce mask size or use a larger mm_per_px")

    iou = _iou(reference, aligned)
    shape_iou = _iou(_fit(reference, 256), _fit(model, 256))
    pose = _pose_diagnostic(reference, model)
    if iou >= iou_warn:
        severity = "pass"
    elif iou >= iou_error:
        severity = "warn"
    else:
        severity = "error"
    overlay = _overlay(reference, aligned, iou=iou, view=view)
    return {
        "iou": round(iou, 4),
        "shape_iou": round(shape_iou, 4),
        "severity": severity,
        "advisory": True,
        "blocking": False,
        "view": view,
        "scale_mode": scale_mode,
        "mm_per_px": mm_per_px or None,
        "iou_warn": iou_warn,
        "iou_error": iou_error,
        "mask": {
            "file": Path(mask_path).name,
            "width": reference_info["width"],
            "height": reference_info["height"],
            "source": reference_info["source"],
            "inverted": reference_info["inverted"],
        },
        "model": {
            "triangles": int(len(triangles)),
            "scale_px_per_mm": projection["scale_px_per_mm"],
            "scale_limited": projection["scale_limited"],
            "clipped": clipped,
        },
        **pose,
        "warnings": warnings,
        "overlay_png": overlay,
    }


__all__ = [
    "DEFAULT_IOU_ERROR",
    "DEFAULT_IOU_WARN",
    "compare",
    "load_mask",
]


def aspect_evidence(
    stl_path: str | Path,
    image_path: str | Path,
    mask_path: str | Path,
    *,
    tolerance: float = 0.10,
) -> dict[str, Any]:
    """Compare the reference silhouette's proportions with the fitted model.

    The picture is assumed to be an orthographic front view: its silhouette is
    wide or tall as the part is, while the model is compared on its two largest
    bounding-box dimensions (depth is the dimension lost in a single view).  This
    is a proportion check, not a shape check - ``model_likeness`` is the shape
    check.  It is advisory: the caller records it next to ``accuracy``.
    """

    info = derive_mask(image_path, mask_path)
    loaded = load_mask(info["path"])
    left, top, right, bottom = _bbox(loaded["mask"])
    width_px = max(1, right - left)
    height_px = max(1, bottom - top)
    reference_ratio = max(width_px, height_px) / min(width_px, height_px)

    vertices = load_stl(stl_path).reshape(-1, 3)
    dims = np.sort(vertices.max(axis=0) - vertices.min(axis=0))[::-1]
    # A drawn or rendered part is rarely a perfect cube; the two largest
    # dimensions are the ones a single view can show.
    model_ratio = float(max(dims[0], dims[1]) / max(min(dims[0], dims[1]), 1e-6))
    relative = abs(model_ratio - reference_ratio) / max(reference_ratio, 1e-6)
    warnings: list[str] = []
    if relative > tolerance:
        warnings.append(
            f"The fitted silhouette is {model_ratio:.2f}:1 where the reference picture is "
            f"{reference_ratio:.2f}:1 ({relative:.0%} off): the image proportions were not "
            "preserved. Refit with size_mm=[x,y,z] when the picture's scale matters, or treat "
            "the result as silhouette evidence only."
        )
    return {
        "method": info["method"],
        "reference_ratio": round(reference_ratio, 3),
        "model_ratio": round(model_ratio, 3),
        "relative_difference": round(relative, 3),
        "tolerance": tolerance,
        "verdict": "warn" if warnings else "ok",
        "note": (
            "Proportion comparison only, assuming an orthographic front view; it is not a "
            "shape check. Run model_likeness for shape evidence."
        ),
        "warnings": warnings,
    }
