"""MCP tools: dimension evidence and advisory silhouette likeness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import AssetStore, validate_asset_id
from ..errors import InvalidArgument, NotFound
from ..evaluation import (
    SPEC_FILE,
    load_spec_file,
    measure_model,
    normalise_spec,
    spec_sha256,
    validation_report,
)
from ..features import measure_features
from ..images import (
    sniff_image_file,
    validate_image_file,
    validate_workspace_image,
)
from ..jobs import sha256_file
from ..likeness import LIKENESS_VIEWS, compare, derive_mask
from ..runtime import Runtime, tool_error
from ..workspace import atomic_write_bytes
from .common import _image_result, _select_images, resolve_revision


def _load_stored_spec(assets: AssetStore, asset_id: str, revision: str) -> dict[str, Any] | None:
    path = assets.revision_dir(asset_id, revision) / SPEC_FILE
    return load_spec_file(path) if path.is_file() else None


def _measure_features(
    rt: Runtime, asset_id: str, revision: str, directory: Path, stl: Path
) -> dict[str, Any]:
    return measure_features(
        directory,
        stl,
        cache_dir=rt.workspace.root / "cache" / "features",
        python=rt.loaded.config.cad.python,
    )


def _resolve_spec(
    rt: Runtime,
    assets: AssetStore,
    asset_id: str,
    revision: str,
    spec: dict[str, Any] | None,
    spec_path: str,
) -> tuple[dict[str, Any] | None, str]:
    if spec is not None and spec_path:
        raise InvalidArgument(
            "Pass either spec (inline JSON) or spec_path, not both",
            hint="Inline spec is easiest for MCP clients; spec_path is for a JSON file.",
        )
    if spec is not None:
        return normalise_spec(spec), "inline"
    if spec_path:
        path = rt.workspace.safe_path(spec_path, must_exist=True)
        return load_spec_file(path), "inline_path"
    return _load_stored_spec(assets, asset_id, revision), "stored"


def _likeness_cache_path(
    rt: Runtime,
    asset_id: str,
    revision: str,
    stl_hash: str,
    mask_path: Path,
    view: str,
    mm_per_px: float,
) -> Path:
    """Return the stable overlay path for one STL/mask/view/scale combination."""
    mask_hash = sha256_file(mask_path)[:8]
    scale = str(mm_per_px).replace(".", "p")
    return rt.workspace.safe_path(
        f"cache/likeness/{asset_id}_{revision}_{stl_hash[:8]}_{mask_hash}_{view}_{scale}.png",
        create_parents=True,
    )


def _stored_mask(directory: Path, manifest_record: dict[str, Any]) -> Path | None:
    record = manifest_record.get("mask") or {}
    name = str(record.get("file") or "")
    if name and (directory / name).is_file():
        return directory / name
    candidates = sorted(directory.glob("mask.*"))
    return candidates[0] if candidates else None


def _stored_views(directory: Path, manifest_record: dict[str, Any]) -> dict[str, Path]:
    """Reference view files stored on the revision, keyed by view name."""

    meta = (manifest_record.get("reference") or {}).get("meta") or {}
    views: dict[str, Path] = {}
    for item in meta.get("views") or []:
        if not isinstance(item, dict):
            continue
        view = str(item.get("view") or "").strip().lower()
        name = str(item.get("file") or "")
        if view and name and (directory / name).is_file():
            views[view] = directory / name
    return views


def _reference_image(directory: Path) -> Path | None:
    params_path = directory / "params.json"
    name = ""
    if params_path.is_file():
        try:
            params = json.loads(params_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            params = {}
        name = str((params.get("reference") or {}).get("file") or "")
    if name and (directory / name).is_file():
        return directory / name
    candidates = sorted(directory.glob("reference.*"))
    return candidates[0] if candidates else None


def register(server: FastMCP, rt: Runtime) -> None:
    _register_model_validate(server, rt)
    _register_model_likeness(server, rt)


__all__ = ["register"]


def _register_model_validate(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_validate",
        description=(
            "Read-only named-dimension validation for a built revision. The revision "
            "may carry a spec (written by model_write) or receive one inline. Measures "
            "the real STL, compares bbox_x/bbox_y/bbox_z/bbox_max/bbox_min/volume_cm3 "
            "with declared nominal values and tolerances, and reports pass/fail/warn/"
            "needs_evidence per dimension. Only measured/user sources can block; "
            "listing/assumed values are advisory. This is not a hole, wall-thickness or "
            "assembly-fit check, and it does not make a model printable by itself."
        ),
    )
    def model_validate(
        asset_id: str,
        revision: str = "",
        spec: dict[str, Any] | None = None,
        spec_path: str = "",
    ) -> dict[str, Any]:
        try:
            validate_asset_id(asset_id)
            assets = AssetStore(rt.workspace)
            manifest, target, directory = resolve_revision(assets, asset_id, revision)
            stl = directory / "model.stl"
            if not stl.is_file():
                raise NotFound(
                    f"Revision {target} has no built model yet",
                    hint=f"Call model_build with asset_id {asset_id!r} first.",
                )
            resolved, source = _resolve_spec(rt, assets, asset_id, target, spec, spec_path)
            actual = measure_model(stl)
            feature_spec = resolved.get("features") if resolved else None
            if feature_spec:
                actual.update(_measure_features(rt, asset_id, target, directory, stl))
            if resolved is None:
                return {
                    "ok": True,
                    "writes_performed": False,
                    "asset_id": asset_id,
                    "revision": target,
                    "profile": None,
                    "status": "needs_evidence",
                    "blocking": False,
                    "complete": False,
                    "summary": {
                        "total": 0,
                        "pass": 0,
                        "fail": 0,
                        "warn": 0,
                        "needs_evidence": 0,
                    },
                    "dimensions": [],
                    "visual_required": False,
                    "remaining_evidence": ["spec"],
                    "evidence": {
                        "actual_source": "model.stl",
                        "bbox_mm": actual["bbox_mm"],
                        "volume_cm3": actual["volume_cm3"],
                        "triangles": actual["triangles"],
                    },
                    "hint": (
                        "No dimension contract on this revision. Pass spec inline, or "
                        "attach one with model_write(..., spec={...}); measure_model() "
                        "still returned the STL bbox above."
                    ),
                }
            report = validation_report(resolved, actual, actual_source="model.stl")
            record = next(
                (item for item in manifest.get("revisions", []) if item.get("revision") == target),
                {},
            )
            stored_spec = record.get("spec") or {}
            return {
                "ok": True,
                "writes_performed": False,
                "asset_id": asset_id,
                "revision": target,
                **report,
                "spec": {
                    "source": source,
                    "sha256": spec_sha256(resolved),
                    "stored_sha256": stored_spec.get("sha256"),
                    "profile": resolved["profile"],
                    "schema_version": resolved["schema_version"],
                },
            }
        except ValueError as exc:
            return tool_error(InvalidArgument(f"Could not validate the model: {exc}"))


def _register_model_likeness(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_likeness",
        description=(
            "Read-only advisory 2D silhouette comparison for one declared view. Uses a "
            "reference mask (stored on the revision, passed as a workspace path, or "
            "derived from the revision's reference image when the picture has a plain "
            "background), renders the built STL in that orthographic view and returns IoU "
            "plus an overlay PNG. With mm_per_px it preserves physical scale; without it "
            "the result is explicitly shape-only. better_pose is a diagnostic (90° "
            "rotations and mirror). Likeness is view-level evidence, not 3D truth, and "
            "never blocks slicing automatically. attach='all' (default) inlines every "
            "overlay; 'iso' only the iso view, 'none' paths only."
        ),
    )
    def model_likeness(
        asset_id: str,
        mask: str = "",
        revision: str = "",
        view: str = "",
        mm_per_px: float = 0.0,
        image: str = "",
        masks: dict[str, str] | None = None,
        attach: str = "all",
    ) -> Any:
        try:
            validate_asset_id(asset_id)
            assets = AssetStore(rt.workspace)
            manifest, target, directory = resolve_revision(assets, asset_id, revision)
            stl = directory / "model.stl"
            if not stl.is_file():
                raise NotFound(
                    f"Revision {target} has no built model yet",
                    hint=f"Call model_build with asset_id {asset_id!r} first.",
                )
            record = next(
                (item for item in manifest.get("revisions", []) if item.get("revision") == target),
                {},
            )
            stored_spec: dict[str, Any] = {}
            spec_path = directory / SPEC_FILE
            if spec_path.is_file():
                try:
                    stored_spec = json.loads(spec_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    stored_spec = {}
            visual = stored_spec.get("visual") or {}
            chosen_view = view or str(visual.get("view") or "front")
            selected_mm = float(mm_per_px) if mm_per_px else float(visual.get("mm_per_px") or 0.0)
            if selected_mm < 0:
                raise InvalidArgument("mm_per_px must be zero or greater")

            auto_masks = False
            if masks is None and not mask and not image:
                stored_views = _stored_views(directory, record)
                if len(stored_views) > 1:
                    derived_views: dict[str, str] = {}
                    for view_name, reference_path in sorted(stored_views.items()):
                        try:
                            derived = derive_mask(
                                reference_path,
                                rt.workspace.safe_path(
                                    "cache/masks/"
                                    f"{asset_id}_{target}_{sha256_file(reference_path)[:8]}_"
                                    f"{view_name}.png",
                                    create_parents=True,
                                ),
                            )
                        except ValueError:
                            continue
                        derived_views[view_name] = str(derived["path"])
                    if derived_views:
                        masks = derived_views
                        auto_masks = True
            if masks:
                unknown = sorted(set(masks) - set(LIKENESS_VIEWS))
                if unknown:
                    raise InvalidArgument(
                        f"unknown likeness view(s): {', '.join(unknown)}",
                        hint=f"Use views from {', '.join(LIKENESS_VIEWS)}.",
                    )
                entries: list[dict[str, Any]] = []
                images: list[tuple[bytes, str, str | None]] = []
                stl_hash = sha256_file(stl)
                for view_name, mask_value in sorted(masks.items()):
                    if not mask_value:
                        raise InvalidArgument(f"mask for view {view_name!r} is empty")
                    view_mask = validate_workspace_image(
                        rt.workspace,
                        mask_value,
                        hint=("Pass a real PNG/JPEG/WebP silhouette inside the workspace."),
                        label=f"mask for view {view_name!r}",
                    )
                    single = compare(stl, view_mask, view=view_name, mm_per_px=selected_mm)
                    overlay = single.pop("overlay_png")
                    cache = _likeness_cache_path(
                        rt, asset_id, target, stl_hash, view_mask, view_name, selected_mm
                    )
                    cached = cache.is_file()
                    if not cached:
                        atomic_write_bytes(cache, overlay, mode=0o644)
                    entries.append(
                        {
                            "view": view_name,
                            "mask": rt.workspace.rel(view_mask),
                            "overlay_path": rt.workspace.rel(cache),
                            "cached": cached,
                            "overlay_reused": cached,
                            **{
                                key: single[key]
                                for key in (
                                    "iou",
                                    "shape_iou",
                                    "severity",
                                    "scale_mode",
                                    "better_pose",
                                    "warnings",
                                )
                                if key in single
                            },
                        }
                    )
                    images.append((overlay, "image/png", f"Likeness overlay, view {view_name}:"))
                if auto_masks:
                    for entry in entries:
                        entry["mask_source"] = "derived from the revision's reference views"
                worst = min(entries, key=lambda item: item["iou"])
                mean = sum(item["iou"] for item in entries) / len(entries)
                images = _select_images(images, attach)
                return _image_result(
                    {
                        "ok": True,
                        "writes_performed": False,
                        "asset_id": asset_id,
                        "revision": target,
                        "images_attached": len(images),
                        "views": entries,
                        "mean_iou": round(mean, 4),
                        "worst_view": worst["view"],
                        "worst_iou": worst["iou"],
                        "mm_per_px": selected_mm or None,
                        "hint": (
                            "Per-view advisory evidence; the worst view is the one to fix. "
                            "Each view needs its own mask, and shape-only IoU is not a size check."
                        ),
                    },
                    images,
                )

            if mask:
                mask_path = validate_workspace_image(
                    rt.workspace,
                    mask,
                    hint=("Pass a real PNG/JPEG/WebP silhouette inside the workspace."),
                    label="mask",
                )
            else:
                mask_path = _stored_mask(directory, record)
                if mask_path is not None:
                    validate_image_file(mask_path, hint="Fix the stored mask.", label="mask")
            mask_source = "supplied" if mask_path is not None else ""
            derived_info: dict[str, Any] = {}
            if mask_path is None:
                reference = (
                    rt.workspace.safe_path(image, must_exist=True)
                    if image
                    else _reference_image(directory)
                )
                if reference is None:
                    raise NotFound(
                        f"Revision {target} has no reference mask",
                        hint=(
                            "Pass mask=<workspace path>, or attach one with model_write(..., "
                            "mask=...). White/opaque pixels mark the object."
                        ),
                    )
                try:
                    derived_info = derive_mask(
                        reference,
                        rt.workspace.safe_path(
                            f"cache/masks/{asset_id}_{target}_{sha256_file(reference)[:8]}.png",
                            create_parents=True,
                        ),
                    )
                except ValueError as exc:
                    raise NotFound(
                        f"Revision {target} has no usable reference mask",
                        hint=(
                            f"Auto-mask could not derive one from the reference image: {exc}. "
                            "Pass mask=<workspace path> with white object pixels on black."
                        ),
                    ) from exc
                mask_path = rt.workspace.safe_path(derived_info["path"], must_exist=True)
                mask_source = f"derived:{derived_info['method']}"

            result = compare(
                stl,
                mask_path,
                view=chosen_view,
                mm_per_px=selected_mm,
            )
            overlay = result.pop("overlay_png")
            cache = _likeness_cache_path(
                rt,
                asset_id,
                target,
                sha256_file(stl),
                mask_path,
                chosen_view,
                selected_mm,
            )
            cached = cache.is_file()
            if not cached:
                atomic_write_bytes(cache, overlay, mode=0o644)

            images: list[tuple[bytes, str, str | None]] = []
            ref_path = (
                rt.workspace.safe_path(image, must_exist=True)
                if image
                else _reference_image(directory)
            )
            ref_mime = None
            if ref_path is not None:
                try:
                    validate_image_file(
                        ref_path,
                        hint="Replace the reference with a real PNG/JPEG/WebP image.",
                        label="reference image",
                    )
                except (InvalidArgument, NotFound):
                    # Returning the reference image is advisory. Keep the old
                    # behaviour of omitting an unusable file rather than failing
                    # the whole likeness comparison.
                    ref_mime = None
                else:
                    ref_mime = sniff_image_file(ref_path)
            if ref_path is not None and ref_mime:
                images.append(
                    (
                        ref_path.read_bytes(),
                        ref_mime,
                        "Reference image (input):",
                    )
                )
            images.append((overlay, "image/png", f"Likeness overlay, view {chosen_view}:"))
            images = _select_images(images, attach)

            payload = {
                "ok": True,
                "writes_performed": False,
                "images_attached": len(images),
                "asset_id": asset_id,
                "revision": target,
                "mask": rt.workspace.rel(mask_path),
                "mask_source": mask_source or "supplied",
                **(
                    {
                        "mask_derived": {
                            "method": derived_info["method"],
                            "coverage": derived_info["coverage"],
                        }
                    }
                    if derived_info
                    else {}
                ),
                "overlay_path": rt.workspace.rel(cache),
                "cached": cached,
                "overlay_reused": cached,
                **result,
                "hint": (
                    "Use this as advisory evidence. Check the mask and view first; "
                    "shape-only IoU is not a size check. A better_pose hint means the "
                    "declared view or orientation may be wrong."
                ),
            }
            return _image_result(payload, images)
        except ValueError as exc:
            return tool_error(InvalidArgument(f"Could not compare likeness: {exc}"))
