"""MCP tools: models."""

from __future__ import annotations

import hashlib
import json
import math
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import INPUT_STEP, AssetStore, validate_asset_id, validate_name
from ..blender import blender_version, run_blender
from ..cad import run_script
from ..drawing import DEFAULT_VIEWS as DRAWING_VIEWS
from ..drawing import run_drawing
from ..errors import (
    InvalidArgument,
    NotFound,
    Print3DError,
)
from ..evaluation import (
    load_spec_file,
    measure_model,
    normalise_spec,
    validation_report,
)
from ..features import measure_features
from ..images import sniff_image_file, sniff_image_mime
from ..jobs import sha256_file
from ..multiview import normalise_views
from ..preview import render_views
from ..render import RenderSpec, render_spec
from ..routing import normalise_route, route_check
from ..runtime import Runtime
from ..script_policy import check_script, summarise
from ..viewer import (
    viewer_alias_path,
)
from ..workspace import atomic_write_bytes, atomic_write_text
from .common import (
    _asset_viewer,
    _image_result,
    _print_gate,
    _reference_meta,
    confirm_or_raise,
)

RENDER_META = "render-meta.json"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _render_cache_key(digest: str, spec: Any) -> str:
    """Stable key: mesh, render parameters and the Blender build."""

    key = {
        "stl": digest,
        "views": list(spec.views),
        "width": spec.width,
        "height": spec.height,
        "samples": spec.samples,
        "engine": spec.engine,
        "blender": blender_version(),
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:10]


ImageBlock = tuple[bytes, str, str | None]


@dataclass(frozen=True, slots=True)
class PreviewContext:
    assets: AssetStore
    manifest: dict[str, Any]
    asset_id: str
    revision: str
    directory: Path
    stl: Path
    spec: RenderSpec
    digest: str
    width: int
    height: int


@dataclass(slots=True)
class BlenderPreview:
    pngs: list[Path]
    engine: str = "software-raster"
    cached: bool = False
    error: str | None = None


def _preview_dimension(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise InvalidArgument(f"{name} must be an integer")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise InvalidArgument(f"{name} must be an integer") from None
    if not math.isfinite(number) or not number.is_integer():
        raise InvalidArgument(f"{name} must be an integer")
    result = int(number)
    if not minimum <= result <= maximum:
        raise InvalidArgument(f"{name} must be between {minimum} and {maximum} pixels")
    return result


def resolve_preview(
    rt: Runtime,
    asset_id: str,
    revision: str,
    views: str,
    width: int,
    height: int,
    quality: str,
) -> tuple[PreviewContext, str]:
    validate_asset_id(asset_id)
    mode = (quality or "raster").strip().lower()
    if mode not in {"raster", "render"}:
        raise InvalidArgument(
            "quality must be 'raster' or 'render'",
            hint="raster is the instant software preview; render uses Cycles.",
        )
    assets = AssetStore(rt.workspace)
    manifest = assets.load(asset_id)
    target = revision or assets.latest_revision(manifest)
    if not target:
        raise InvalidArgument(
            f"Asset {asset_id} has no revisions",
            hint="Call model_write first.",
        )
    assets.require_geometry(manifest, target)
    directory = assets.revision_dir(asset_id, target)
    stl = directory / "model.stl"
    requested_width = _preview_dimension(width, "width", 320, 1600)
    requested_height = _preview_dimension(height, "height", 240, 1200)
    spec = render_spec("views", views, width=requested_width, height=requested_height)
    digest = sha256_file(stl)[:8]
    return (
        PreviewContext(
            assets=assets,
            manifest=manifest,
            asset_id=asset_id,
            revision=target,
            directory=directory,
            stl=stl,
            spec=spec,
            digest=digest,
            width=requested_width,
            height=requested_height,
        ),
        mode,
    )


def raster_preview(rt: Runtime, ctx: PreviewContext) -> tuple[bytes, Path, bool]:
    wanted = ctx.spec.views
    view_key = "-".join(wanted)
    cache = rt.workspace.safe_path(
        "cache/previews/"
        f"{ctx.asset_id}_{ctx.revision}_{ctx.digest}_"
        f"{ctx.width}x{ctx.height}_{view_key}.png",
        create_parents=True,
    )
    cached = cache.is_file()
    if cached:
        return cache.read_bytes(), cache, True
    caption = f"{ctx.manifest.get('name') or ctx.asset_id} {ctx.revision}"
    try:
        png = render_views(
            ctx.stl,
            views=wanted,
            width=ctx.width,
            height=ctx.height,
            caption=caption,
        )
    except ValueError as exc:
        raise InvalidArgument(
            f"Cannot render the model: {exc}",
            hint="Check the views names or rebuild the model.",
            details={"views": list(wanted)},
        ) from None
    atomic_write_bytes(cache, png, mode=0o644)
    return png, cache, False


def _contained_reference(directory: Path, reference_file: str) -> bool:
    if not reference_file or Path(reference_file).name != reference_file:
        return False
    candidate = directory / reference_file
    try:
        return candidate.resolve().is_relative_to(directory.resolve())
    except OSError:
        return False


def reference_preview(ctx: PreviewContext) -> tuple[list[ImageBlock], str]:
    directory = ctx.directory
    reference_file = ""
    params_path = directory / "params.json"
    if params_path.is_file():
        try:
            params = json.loads(params_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            params = {}
        if not isinstance(params, dict):
            params = {}
        reference = params.get("reference")
        reference_file = str(reference.get("file") or "") if isinstance(reference, dict) else ""
    if not reference_file:
        candidates = sorted(directory.glob("reference.*"))
        reference_file = candidates[0].name if candidates else ""
    if reference_file and not _contained_reference(directory, reference_file):
        reference_file = ""
    images: list[ImageBlock] = []
    if reference_file:
        ref_path = directory / reference_file
        if ref_path.is_file():
            data = ref_path.read_bytes()
            ref_mime = sniff_image_mime(data[:32]) or "image/png"
            images.append((data, ref_mime, "Concept reference (what was asked for):"))
    return images, reference_file


def blender_preview(rt: Runtime, ctx: PreviewContext) -> BlenderPreview:
    spec = ctx.spec
    key = _render_cache_key(ctx.digest, spec)
    workdir = rt.workspace.safe_path(
        f"cache/previews/{ctx.asset_id}_{ctx.revision}_{ctx.digest}_render_{key}",
        create_parents=True,
    )
    meta_path = workdir / RENDER_META
    expected = [workdir / f"render_{view}.png" for view in spec.views]
    if meta_path.is_file() and all(path.is_file() for path in expected):
        meta = _read_json(meta_path)
        engine = f"blender-{str(meta.get('engine') or 'cycles').lower()}"
        return BlenderPreview(pngs=expected, engine=engine, cached=True)

    try:
        result = run_blender(
            import_stl=ctx.stl,
            workdir=workdir,
            render=spec,
            save_blend=False,
            timeout_s=float(rt.loaded.config.render.timeout_s),
        )
    except Print3DError as exc:  # Blender missing is not a preview failure
        return BlenderPreview(pngs=[], error=exc.message)

    shots = (result.render or {}).get("images") or []
    pngs = [
        workdir / shot["file"]
        for shot in shots
        if isinstance(shot, dict) and shot.get("file")
    ]
    pngs = [path for path in pngs if path.is_file()]
    if result.ok and pngs:
        engine = (
            f"blender-"
            f"{((result.render or {}).get('engine') or 'cycles').lower()}"
        )
        atomic_write_text(
            meta_path,
            json.dumps(
                {
                    "engine": (result.render or {}).get("engine"),
                    "seconds": (result.render or {}).get("seconds"),
                    "version": result.version,
                },
                sort_keys=True,
            ),
            mode=0o644,
        )
        return BlenderPreview(pngs=pngs, engine=engine, cached=False)
    return BlenderPreview(
        pngs=pngs,
        engine=f"blender-{str((result.render or {}).get('engine') or 'cycles').lower()}"
        if pngs
        else "software-raster",
        error=result.error or ((result.render or {}).get("error") or "no rendered images"),
    )


def preview_response(
    rt: Runtime,
    ctx: PreviewContext,
    *,
    mode: str,
    images: list[ImageBlock],
    image_path: Path,
    engine: str,
    cached: bool,
    reference_file: str,
    render_error: str | None,
) -> dict[str, Any]:
    asset_id = ctx.asset_id
    target = ctx.revision
    viewer_file = viewer_alias_path(
        ctx.assets.asset_dir(asset_id),
        name=str(ctx.manifest.get("name") or ""),
        asset_id=asset_id,
    )
    payload: dict[str, Any] = {
        "ok": True,
        "writes_performed": False,
        "asset_id": asset_id,
        "revision": target,
        "quality": mode,
        "engine": engine,
        "image_path": rt.workspace.rel(image_path),
        "viewer_path": rt.workspace.rel(viewer_file) if viewer_file.is_file() else None,
        "viewer_file": str(viewer_file) if viewer_file.is_file() else None,
        "cached": cached,
        "views": list(ctx.spec.views),
        "width": ctx.width,
        "height": ctx.height,
        "bytes": sum(len(block[0]) for block in images),
        "reference": rt.workspace.rel(ctx.directory / reference_file)
        if reference_file
        else None,
        "hint": (
            "Compare the render with the request and the concept reference. "
            "If proportions or features are wrong, edit model.py and call "
            "model_write (new revision) then model_build again."
        ),
    }
    if render_error:
        payload["render_error"] = render_error
        payload["hint"] = (
            "quality='render' did not complete all requested views. "
            + (
                "This is the software raster fallback. "
                if engine == "software-raster"
                else "Available Cycles views are attached; missing views were not replaced. "
            )
            + "Read render_error, then check Blender 4.2+ and render.blender_path."
        )
    return _image_result(payload, images)


def render_model_preview(
    rt: Runtime,
    asset_id: str,
    revision: str = "",
    views: str = "",
    width: int = 900,
    height: int = 700,
    quality: str = "raster",
) -> Any:
    ctx, mode = resolve_preview(rt, asset_id, revision, views, width, height, quality)
    wanted = ctx.spec.views
    images, reference_file = reference_preview(ctx)
    render_error: str | None = None
    engine = "software-raster"
    cached = False
    pngs: list[Path] = []
    if mode == "render":
        rendered = blender_preview(rt, ctx)
        pngs = rendered.pngs
        engine = rendered.engine
        cached = rendered.cached
        render_error = rendered.error

    image_path: Path
    if pngs:
        for path in pngs:
            images.append(
                (
                    path.read_bytes(),
                    "image/png",
                    f"Cycles render ({path.stem.removeprefix('render_')}, "
                    f"revision {ctx.revision}):",
                )
            )
        image_path = pngs[0]
    if not pngs:
        png, image_path, cached = raster_preview(rt, ctx)
        engine = "software-raster"
        images.append(
            (
                png,
                "image/png",
                f"Rendered model, revision {ctx.revision} "
                f"(views: {', '.join(wanted)}):",
            )
        )

    return preview_response(
        rt,
        ctx,
        mode=mode,
        images=images,
        image_path=image_path,
        engine=engine,
        cached=cached,
        reference_file=reference_file,
        render_error=render_error,
    )


def register(server: FastMCP, rt: Runtime) -> None:
    _register_model_write(server, rt)
    _register_model_build(server, rt)
    _register_model_drawing(server, rt)
    _register_model_preview(server, rt)
    _register_model_view(server, rt)


def _register_model_write(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="model_write",
            description=(
                "Store a build123d script as a new asset revision, without calling any "
                "LLM. The script must follow Print3D's contract (from build123d import *, "
                "a build_part() returning one solid, PARAMS in mm, base on z=0) and passes "
                "the static safety checks; nothing is executed here. Use asset_id to "
                "append to an existing asset, or name to create one. Optional `reference` "
                "attaches a concept image (the image_path returned by image(action='generate')) to "
                "this revision so the model has a visual record of the request. "
                "Optional `images` attaches 2-4 reference views instead (same view names as "
                "generate: front, left, back, right; front required) and stores each one on "
                "the revision, so model_likeness can compare every view without extra masks. "
                "Optional `spec` (or `spec_path` to a workspace JSON file) stores a task profile and "
                "named dimensions with the revision; `mask` stores a reference silhouette. "
                "Optional `route` stores the decision from the route tool (its record field) "
                "so every later build can report whether the geometry still matches it. "
                "WRITES files: confirm must be exactly 'WRITE <name>' for a new asset or "
                "'WRITE <asset_id>' to append. Then call model_build."
            ),
        )
        def model_write(
            script: str,
            confirm: str,
            name: str = "",
            asset_id: str = "",
            prompt: str = "",
            reference: str = "",
            spec: dict[str, Any] | None = None,
            spec_path: str = "",
            mask: str = "",
            route: dict[str, Any] | None = None,
            images: list[Any] | None = None,
        ) -> dict[str, Any]:
            target = asset_id or name
            expected = f"WRITE {target}"
            confirm_or_raise(confirm, expected)
            if not isinstance(script, str) or not script.strip():
                raise InvalidArgument(
                    "script must not be empty",
                    hint="Send the complete Python source of model.py.",
                )
            try:
                route_record = normalise_route(route)
            except ValueError as exc:
                raise InvalidArgument(
                    str(exc),
                    hint=(
                        "Pass the record field returned by route as route=; it already "
                        "carries chosen/recommended/confidence/signals."
                    ),
                ) from exc

            assets = AssetStore(rt.workspace)
            if asset_id:
                validate_asset_id(asset_id)
                manifest = assets.load(asset_id)
            else:
                name = validate_name(name)
                manifest = None

            checks = summarise(check_script(script))
            if not checks["ok"]:
                raise InvalidArgument(
                    "The script failed Print3D's safety checks; nothing was stored",
                    hint="See details.issues for line numbers, then call model_write again.",
                    details={"issues": checks["errors"]},
                )

            if spec is not None and spec_path:
                raise InvalidArgument(
                    "Pass either spec (inline JSON) or spec_path, not both",
                    hint="Inline spec is easiest for MCP clients; spec_path is for a JSON file.",
                )
            stored_spec: dict[str, Any] | None = None
            if spec is not None:
                stored_spec = normalise_spec(spec)
            elif spec_path:
                stored_spec = load_spec_file(
                    rt.workspace.safe_path(spec_path, must_exist=True)
                )

            mask_path: Path | None = None
            if mask:
                mask_path = rt.workspace.safe_path(mask, must_exist=True)
                if mask_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                    raise InvalidArgument(
                        "mask must be a PNG, JPEG or WebP image",
                        hint="White or opaque pixels mark the object; holes must stay black/transparent.",
                        details={"path": mask},
                    )
                if sniff_image_file(mask_path) is None:
                    raise InvalidArgument(
                        "mask is not a valid image file",
                        hint="Pass a real PNG/JPEG/WebP silhouette inside the workspace.",
                        details={"path": mask},
                    )

            if images and reference:
                raise InvalidArgument(
                    "Pass either reference (one image) or images (2-4 views), not both",
                    hint="images uses front/left/back/right view names; reference is a single picture.",
                )
            view_entries: list[tuple[str, Path]] = []
            if images:
                try:
                    wanted = normalise_views(images, minimum=1, front_required=True)
                except ValueError as exc:
                    raise InvalidArgument(
                        str(exc),
                        hint=(
                            "Use the same view names as generate(images=...): front, left, "
                            "back, right (front required; a single picture counts as front)."
                        ),
                    ) from exc
                for view, raw in wanted:
                    view_path = rt.workspace.safe_path(raw, must_exist=True)
                    if view_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                        raise InvalidArgument(
                            f"reference view {view!r} must be a PNG, JPEG or WebP image",
                            hint="Use image(action='import') to register a file first.",
                            details={"path": raw},
                        )
                    if sniff_image_file(view_path) is None:
                        raise InvalidArgument(
                            f"reference view {view!r} is not a valid image file",
                            hint="Check the file is a real image, then retry.",
                            details={"path": raw},
                        )
                    view_entries.append((view, view_path))

            reference_path: Path | None = None
            reference_meta: dict[str, Any] = {}
            view_artifacts: dict[str, Path] = {}
            if view_entries:
                reference_path = view_entries[0][1]
                reference_meta = {
                    "source_path": rt.workspace.rel(reference_path),
                    "mode": "multiview",
                    "views": [
                        {
                            "view": view,
                            "file": f"reference-{view}{path.suffix.lower()}",
                            "source_path": rt.workspace.rel(path),
                        }
                        for view, path in view_entries
                    ],
                }
                view_artifacts = {
                    f"reference-{view}{path.suffix.lower()}": path
                    for view, path in view_entries
                }
            if reference:
                reference_path = rt.workspace.safe_path(reference, must_exist=True)
                if reference_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                    raise InvalidArgument(
                        "reference must be a PNG, JPEG or WebP image",
                        hint="Use the image_path returned by image(action='generate').",
                        details={"path": reference},
                    )
                if sniff_image_file(reference_path) is None:
                    raise InvalidArgument(
                        "reference is not a valid image file",
                        hint="Use the image_path returned by image(action='generate').",
                        details={"path": reference},
                    )
                reference_meta = _reference_meta(rt, reference_path)
                if not prompt.strip():
                    prompt = str(reference_meta.get("prompt") or "")

            if manifest is None:
                manifest = assets.create(name)

            record = assets.add_revision(
                manifest["asset_id"],
                script,
                prompt=prompt.strip() or "(written by an MCP client)",
                model="external",
                modeler="mcp-client",
                checks=checks,
                reference=reference_path,
                reference_meta=reference_meta,
                spec=stored_spec,
                mask=mask_path,
                route=route_record,
                artifacts=view_artifacts or None,
            )
            return {
                "ok": True,
                "writes_performed": True,
                "asset_id": manifest["asset_id"],
                "name": manifest["name"],
                "revision": record["revision"],
                "script_path": rt.workspace.rel(
                    assets.revision_dir(manifest["asset_id"], record["revision"]) / "model.py"
                ),
                "sha256": record["sha256"],
                "checks": checks,
                "reference": record["reference"],
                "spec": record.get("spec") or {},
                "mask": record.get("mask") or {},
                "route": record.get("route") or {},
                "hint": (
                    f"Call model_build with asset_id {manifest['asset_id']!r} and "
                    f"confirm 'BUILD {manifest['asset_id']}'."
                ),
            }


def _register_model_build(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="model_build",
            description=(
                "Execute a stored asset revision in Print3D's sandboxed build123d "
                "interpreter (CPU/time/file limits, no API keys in the environment) and "
                "attach the result to that revision. Returns real geometry checks "
                "(watertight, boundary/non-manifold edges, bbox, volume) and stores "
                "model.stl/model.step plus a self-contained interactive viewer.html. "
                "Pass `input` with a .step/.stp path to import an existing part: the "
                "file is copied into the revision as input.step and its absolute path "
                "is exposed to the script as the module global INPUT_STEP, so a script "
                "can do `part = import_step(INPUT_STEP)` and edit or re-validate it "
                "without redrawing geometry. This is the feedback step of the closed "
                "loop: read the checks, fix the script, call model_write again, and call "
                "`present` with viewer_file so the user can open the 3D preview. WRITES "
                "files: confirm must be exactly 'BUILD <asset_id>'."
            ),
        )
        def model_build(
            asset_id: str,
            confirm: str,
            revision: str = "",
            input: str = "",
        ) -> dict[str, Any]:
            validate_asset_id(asset_id)
            expected = f"BUILD {asset_id}"
            confirm_or_raise(confirm, expected)
            assets = AssetStore(rt.workspace)
            manifest = assets.load(asset_id)
            if manifest.get("kind", "build123d") != "build123d":
                raise InvalidArgument(
                    f"Asset {asset_id} was produced by {manifest.get('kind')} and has no build123d script",
                    hint="Use model_preview, then blender_scene(action=\"build\") or generate(action=\"local\") to add a revision.",
                )
            target = revision or assets.latest_written(manifest)
            if not target:
                raise InvalidArgument(
                    f"Asset {asset_id} has no revisions",
                    hint="Call model_write first.",
                )
            if revision:
                assets.revision_record(manifest, revision)
            script_path, script = assets.read_script(asset_id, target)
            checks = summarise(check_script(script))
            if not checks["ok"]:
                raise InvalidArgument(
                    "The stored script failed safety checks; refusing to execute it",
                    details={"issues": checks["errors"]},
                )

            input_record: dict[str, Any] = {}
            input_step: Path | None = None
            if input:
                input_record = assets.store_input(asset_id, target, input)
                input_step = assets.revision_dir(asset_id, target) / INPUT_STEP

            cad = rt.loaded.config.cad
            workdir = rt.workspace.safe_path(
                f"cache/builds/{asset_id}_{target}_{secrets.token_hex(4)}",
                create_parents=True,
            )
            try:
                result = run_script(
                    script_path,
                    workdir=workdir,
                    input_step=input_step,
                    timeout_s=cad.timeout_s,
                    python=cad.python,
                )
            except Exception as exc:
                # A revision that never produced geometry must not stay
                # "pending"; a retry over an existing built revision keeps its
                # last good geometry.
                if assets.revision_record(manifest, target).get("status") != "built":
                    assets.fail_revision(
                        asset_id,
                        target,
                        error=str(exc) or exc.__class__.__name__,
                        hint=getattr(exc, "hint", None),
                    )
                raise

            stored: dict[str, Path] = {}
            if result.ok:
                for value in result.artifacts.values():
                    path = Path(value)
                    if path.is_file():
                        stored[f"model{path.suffix or '.stl'}"] = path
            build = result.to_dict()
            if input_record:
                build["input"] = input_record
            if result.ok:
                assets.record_build(
                    asset_id,
                    target,
                    build=build,
                    artifacts=stored,
                )
            else:
                assets.fail_revision(
                    asset_id,
                    target,
                    error=result.error or "Build failed",
                    hint=result.hint,
                    build=build,
                )

            validation: dict[str, Any] | None = None
            spec_path = assets.revision_dir(asset_id, target) / "spec.json"
            if result.ok and spec_path.is_file():
                try:
                    spec = load_spec_file(spec_path)
                    directory = assets.revision_dir(asset_id, target)
                    actual = measure_model(directory / "model.stl")
                    if spec.get("features"):
                        actual.update(
                            measure_features(
                                directory,
                                directory / "model.stl",
                                cache_dir=rt.workspace.root / "cache" / "features",
                                python=rt.loaded.config.cad.python,
                            )
                        )
                    validation = validation_report(spec, actual, actual_source="model.stl")
                except (Print3DError, ValueError) as exc:
                    validation = {
                        "status": "needs_evidence",
                        "blocking": False,
                        "complete": False,
                        "error": str(exc),
                        "hint": "The stored spec could not be evaluated; fix it and call model_validate.",
                    }

            viewer: dict[str, Any] = {}
            print_gate: dict[str, Any] | None = None
            if result.ok:
                stl_path = assets.revision_dir(asset_id, target) / "model.stl"
                if stl_path.is_file():
                    print_gate = _print_gate(stl_path)
                viewer = _asset_viewer(rt, assets, assets.load(asset_id), selected=target)

            hint = (
                "Review the checks, open viewer_file for an interactive look, then slice. "
                "If a check failed, fix the script and call model_write followed by model_build."
            )
            if input_record:
                hint = (
                    "STEP input stored as input.step; the script reads it through the "
                    "INPUT_STEP global. " + hint
                )
            if not result.ok:
                hint = result.hint or (
                    "Build failed; read error/stderr_tail above, fix model.py and "
                    "call model_write, then model_build again."
                )
            elif print_gate and print_gate["status"] == "fail":
                hint = (
                    "Build succeeded, but the mesh is not watertight; slicing will refuse "
                    "it. Read print_gate, fix the script (merge solids, close holes), then "
                    "call model_write and model_build again."
                )
            elif validation and validation.get("status") == "fail":
                hint = (
                    "Build succeeded, but named dimensions failed validation. "
                    "Read validation.dimensions, fix the script, then call model_write "
                    "and model_build again; do not treat the build as accepted."
                )
            elif validation and validation.get("status") == "needs_evidence":
                hint = (
                    "Build succeeded; dimension evidence is still incomplete. "
                    "Read validation.remaining_evidence and call model_validate."
                )
            elif validation and validation.get("remaining_evidence"):
                remaining = ", ".join(validation["remaining_evidence"])
                hint = (
                    f"Build succeeded and the dimension gate is {validation.get('status')}. "
                    f"Still required before acceptance: {remaining}. Read validation, "
                    "then run model_likeness or record the human review; do not treat the "
                    "build alone as accepted."
                )
            stored_input = assets.stored_input(asset_id, target)
            routing = route_check(assets.revision_record(assets.load(asset_id), target))
            if result.ok and routing and routing["status"] == "warn":
                hint += (
                    " Route check: the geometry does not match the recorded decision; "
                    "read route_check."
                )
            return {
                "ok": result.ok,
                "writes_performed": True,
                "asset_id": asset_id,
                "revision": target,
                "exit_code": result.exit_code,
                "duration_s": round(result.duration_s, 2),
                "timed_out": result.timed_out,
                "checks": result.checks,
                "validation": validation,
                "print_gate": print_gate,
                "status": "built" if result.ok else "failed",
                "artifacts": sorted(stored),
                **({"input": stored_input} if stored_input else {}),
                **({"route_check": routing} if routing else {}),
                "error": result.error,
                "error_code": result.code,
                "stdout_tail": result.stdout[-2000:],
                "stderr_tail": result.stderr[-2000:],
                **viewer,
                "hint": hint,
            }


def _register_model_drawing(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="model_drawing",
            description=(
                "Project a built revision's model.step into an engineering drawing: one "
                "sheet with "
                + ", ".join(DRAWING_VIEWS)
                + " views laid out third-angle, dashed hidden lines (orthographic views) and "
                "view labels, "
                "written as drawing.svg and drawing.dxf inside the revision. Use it "
                "after model_build when a printed sheet is wanted, or to hand the part "
                "to someone without a slicer. Returns the sheet size and per-view edge "
                "counts; export the files with asset(action='export', artifact='svg' or 'dxf'). "
                "WRITES files: confirm must be exactly 'DRAWING <asset_id>'."
            ),
        )
        def model_drawing(
            asset_id: str,
            confirm: str,
            revision: str = "",
            views: str = "",
            scale: float = 1.0,
            hidden: bool = True,
        ) -> dict[str, Any]:
            validate_asset_id(asset_id)
            expected = f"DRAWING {asset_id}"
            confirm_or_raise(confirm, expected)
            assets = AssetStore(rt.workspace)
            manifest = assets.load(asset_id)
            target = revision or assets.latest_revision(manifest)
            if not target:
                raise InvalidArgument(
                    f"Asset {asset_id} has no revisions",
                    hint="Call model_write first.",
                )
            record = next(
                (item for item in manifest.get("revisions", []) if item.get("revision") == target),
                {},
            )
            if "model.step" not in (record.get("artifacts") or {}):
                raise NotFound(
                    f"Revision {target} has no STEP artifact to draw",
                    hint=(
                        f"Call model_build with asset_id {asset_id!r} first; "
                        "drawings are projected from model.step."
                    ),
                )
            step_path = assets.revision_dir(asset_id, target) / "model.step"
            cad = rt.loaded.config.cad
            workdir = rt.workspace.safe_path(
                f"cache/drawings/{asset_id}_{target}_{secrets.token_hex(4)}",
                create_parents=True,
            )
            result = run_drawing(
                step_path,
                workdir=workdir,
                views=views,
                scale=scale,
                hidden=hidden,
                timeout_s=cad.timeout_s,
                python=cad.python,
            )
            if not result.ok:
                return {
                    "ok": False,
                    "writes_performed": False,
                    "asset_id": asset_id,
                    "revision": target,
                    "error": result.error,
                    "timed_out": result.timed_out,
                    "stdout_tail": result.stdout[-2000:],
                    "stderr_tail": result.stderr[-2000:],
                    "hint": result.hint
                    or "Fix the geometry, rebuild, then call model_drawing again.",
                }
            files = {key: Path(value) for key, value in result.files.items()}
            record_out = assets.record_output(
                asset_id,
                target,
                key="drawing",
                meta={
                    "views": [item["name"] for item in (result.checks.get("views") or [])],
                    "scale": result.checks.get("scale"),
                    "hidden": result.checks.get("hidden"),
                    "sheet_mm": result.checks.get("sheet_mm"),
                    "warnings": result.warnings,
                },
                files=files,
            )
            drawing = record_out.get("drawing") or {}
            return {
                "ok": True,
                "writes_performed": True,
                "asset_id": asset_id,
                "revision": target,
                "duration_s": round(result.duration_s, 2),
                "sheet_mm": result.checks.get("sheet_mm"),
                "views": result.checks.get("views"),
                "edges": result.checks.get("edges"),
                "files": sorted(drawing.get("files") or {}),
                "warnings": result.warnings,
                "hint": (
                    "Open drawing.svg in a browser or drawing.dxf in a CAD tool; "
                    "copy them out with asset(action='export', artifact='svg') or ('dxf')."
                ),
            }


def _register_model_preview(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="model_preview",
            description=(
                "Render a built revision's model.stl to a PNG with labelled orthographic "
                "views (iso/front/top/right by default) and return it inline, together "
                "with the concept reference when the revision has one. Use "
                "quality='render' for a Cycles studio render (slower, needs Blender "
                "4.2+); the default 'raster' path is an instant software render. The "
                "response names the engine so a raster preview is never mistaken for a "
                "final render. Read-only for assets: previews are cached under "
                "cache/previews/."
            ),
        )
        def model_preview(
            asset_id: str,
            revision: str = "",
            views: str = "",
            width: int = 900,
            height: int = 700,
            quality: str = "raster",
        ) -> Any:
            return render_model_preview(
                rt,
                asset_id,
                revision=revision,
                views=views,
                width=width,
                height=height,
                quality=quality,
            )


def _register_model_view(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="model_view",
            description=(
                "Write one self-contained interactive 3D viewer (HTML, orbit / pan / "
                "zoom, no server or CDN) per asset. The file embeds every built "
                "revision and has a revision dropdown, so only one file is ever handed "
                "to the user. Open it in a browser or pass it to `present`. WRITES one "
                "file in the asset directory: confirm must be exactly 'VIEW <asset_id>'."
            ),
        )
        def model_view(asset_id: str, confirm: str, revision: str = "") -> dict[str, Any]:
            token = validate_asset_id(asset_id)
            expected = f"VIEW {token}"
            confirm_or_raise(confirm, expected)

            assets = AssetStore(rt.workspace)
            manifest = assets.load(token)
            target = revision or assets.latest_revision(manifest)
            if not target:
                raise InvalidArgument(
                    f"Asset {token} has no revisions",
                    hint="Call model_write first.",
                )
            directory = assets.revision_dir(token, target)
            stl = directory / "model.stl"
            if not stl.is_file():
                raise InvalidArgument(
                    f"Revision {target} has no built model yet",
                    hint=(
                        f"Call model_build with asset_id {token!r} and "
                        f"confirm 'BUILD {token}' first."
                    ),
                )

            viewer = _asset_viewer(rt, assets, manifest, selected=target)
            if "viewer_error" in viewer:
                raise InvalidArgument(
                    f"Cannot build the 3D viewer: {viewer['viewer_error']}",
                    hint="Reduce the triangle count or inspect the STL.",
                )
            return {
                "ok": True,
                "writes_performed": True,
                "asset_id": token,
                "revision": target,
                "viewer_path": viewer["viewer_path"],
                "viewer_file": viewer["viewer_file"],
                "viewer_revision": viewer["viewer_revision"],
                "viewer_revisions": viewer["viewer_revisions"],
                "file": Path(viewer["viewer_file"]).name,
                "triangles": viewer["viewer_triangles"],
                "bytes": viewer["viewer_bytes"],
                "hint": (
                    "Open the HTML in a browser to switch revisions, orbit, pan, "
                    "zoom, spin and save a PNG. Call `present` with viewer_file to "
                    "give the user an open action in DSH."
                ),
            }
