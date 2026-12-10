"""MCP tools: generating."""

from __future__ import annotations

import math
import os
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .. import blender_attach
from ..assets import AssetStore, validate_asset_id, validate_name
from ..blender import run_blender
from ..blender_ops import catalog as op_catalog
from ..blender_ops import compile_program
from ..blender_policy import check_blender_script
from ..cloud import build_provider, download_model, multiview_slots, to_stl
from ..errors import (
    AdapterUnavailable,
    ConfigError,
    InvalidArgument,
    NotFound,
    Print3DError,
)
from ..evaluation import normalise_spec
from ..evidence import evidence, size_spec
from ..images import MAX_IMAGE_BYTES
from ..likeness import aspect_evidence
from ..local_mesh import DEFAULT_TIMEOUT_S as LOCAL_GENERATION_TIMEOUT
from ..local_mesh import run_local
from ..mesh import stats_for_stl
from ..mesh_fit import DEFAULT_MAX_TRIANGLES, SUPPORTED_SUFFIXES, fit_script, target_spec
from ..multiview import check_views, normalise_views
from ..numbers import is_finite_number
from ..render import render_spec
from ..routing import normalise_route, route_check
from ..runner import JobRunner
from ..runtime import Runtime, tool_error
from ..script_policy import summarise
from ..workspace import atomic_write_bytes
from .common import (
    _asset_viewer,
    _image_input,
    confirm_or_raise,
)

_VIEW_SUFFIXES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def _normalise_views(
    images: list[Any], slots: tuple[str, ...]
) -> list[tuple[str, Path]]:
    """Map ``images`` to ``[(view, path)]`` in the provider's canonical order.

    A plain path list is read positionally as ``slots`` order (front, left,
    back, right); a dict list names each view explicitly with ``view`` and
    ``path`` (``image`` also works).  Views must be unique, the front view is
    required, and every file must be a PNG/JPEG/WebP under 12 MB.
    """

    if not slots:
        raise InvalidArgument(
            "This provider has no multi-view API",
            hint="Use adapter tripo or hunyuan, or send one reference image instead.",
        )
    if not isinstance(images, list) or not 2 <= len(images) <= len(slots):
        raise InvalidArgument(
            f"Pass 2 to {len(slots)} view images",
            hint=f"Supported views: {', '.join(slots)}; the front view is required.",
        )
    if any(isinstance(item, str) for item in images) and not all(
        isinstance(item, str) for item in images
    ):
        raise InvalidArgument(
            "Do not mix plain paths and {view, path} entries; use one form"
        )
    try:
        entries = normalise_views(images, slots=slots, minimum=2, front_required=True)
    except ValueError as exc:
        raise InvalidArgument(
            str(exc),
            hint=f"Supported views: {', '.join(slots)}; the front view is required.",
        ) from exc
    ordered: list[tuple[str, Path]] = []
    for view, raw in entries:
        path = _image_input(raw, hint='Call image(action="import") first or pass a valid path.')
        if path.suffix.lower() not in _VIEW_SUFFIXES:
            raise InvalidArgument(
                f"Unsupported view image type: {path.suffix or 'none'}",
                hint="Use PNG, JPEG or WebP.",
            )
        if path.stat().st_size > MAX_IMAGE_BYTES:
            raise InvalidArgument(f"The view image {path.name} is larger than 12 MB")
        ordered.append((view, path))
    return ordered


def generate_cloud(
    rt: Runtime,
    provider: str,
    name: str,
    confirm: str,
    prompt: str = "",
    image: str = "",
    images: list[Any] | None = None,
    verify_views: bool = True,
    timeout_s: int = 0,
    size_mm: list[float] | None = None,
    max_dimension_mm: float = 0.0,
    max_triangles: int = DEFAULT_MAX_TRIANGLES,
) -> dict[str, Any]:
    name = validate_name(name)
    expected = f"CLOUD {name}"
    confirm_or_raise(confirm, expected)
    if not prompt.strip() and not image and not images:
        raise InvalidArgument(
            "Provide prompt, image, images, or a combination",
            hint=(
                "Cloud providers accept a text prompt, one reference image, or 2-4 "
                "view images (front required); a prompt cannot accompany views."
            ),
        )
    if images and (prompt.strip() or image):
        raise InvalidArgument(
            "Multi-view generation takes view images only",
            hint="Remove prompt/image, or send a single reference image instead.",
        )
    try:
        exact, uniform = (
            target_spec(size_mm, max_dimension_mm)
            if (size_mm or max_dimension_mm)
            else (None, 0.0)
        )
    except ValueError as exc:
        raise InvalidArgument(
            str(exc),
            hint="Use size_mm=[x,y,z] for an exact envelope, or max_dimension_mm for uniform scaling.",
        ) from None
    if not 1_000 <= int(max_triangles) <= 400_000:
        raise InvalidArgument(
            "max_triangles must be between 1000 and 400000",
            details={"max_triangles": max_triangles},
        )
    fit_requested = bool(exact or uniform)

    entry = rt.loaded.config.providers.cloud.get(provider)
    if entry is None:
        raise InvalidArgument(
            f"Unknown cloud provider: {provider}",
            hint="Add providers.cloud.<id> to config.json; `print3d config` shows the file.",
            details={"configured": sorted(rt.loaded.config.providers.cloud)},
        )
    if not entry.get("enabled", True):
        raise AdapterUnavailable(
            f"Cloud provider {provider!r} is disabled",
            hint="Set providers.cloud.<id>.enabled to true.",
        )
    adapter = str(entry.get("adapter") or provider).strip().lower().replace("-", "_")

    image_path: Path | None = None
    if image:
        image_path = _image_input(
            image, hint="Call image(action=\"import\") first or pass a valid path."
        )
        if image_path.stat().st_size > MAX_IMAGE_BYTES:
            raise InvalidArgument("The reference image is larger than 12 MB")

    views: list[tuple[str, Path]] = []
    views_check: dict[str, Any] | None = None
    if images:
        views = _normalise_views(images, multiview_slots(adapter))
        image_path = views[0][1]
        if verify_views:
            views_check = check_views(views)
            if views_check["status"] == "different":
                worst = min(pair["score"] for pair in views_check["pairs"])
                raise InvalidArgument(
                    "The images do not look like the same object from different angles "
                    f"(worst pair score {worst:.2f})",
                    hint=(
                        "Use pictures of one object under the same lighting, with the "
                        "front view first; pass options={'verify_views': false} to "
                        "submit anyway (the provider will still charge credits)."
                    ),
                    details={"views_check": views_check},
                )

    api_key = rt.secrets.provider_key(provider, api_key_env=entry.get("api_key_env"))
    secret_id = os.environ.get(str(entry.get("secret_id_env") or "")) or (
        rt.secrets.provider_field(provider, "secret_id")
    )
    secret_key = os.environ.get(str(entry.get("secret_key_env") or "")) or (
        rt.secrets.provider_field(provider, "secret_key")
    )
    if adapter == "tripo" and not api_key:
        raise AdapterUnavailable(
            "No Tripo API key",
            hint=f"Set {entry.get('api_key_env') or 'TRIPO_API_KEY'}.",
        )
    if adapter == "hunyuan_openai" and not api_key:
        raise AdapterUnavailable(
            "No API key for the Hunyuan OpenAI-compatible provider",
            hint=f"Set {entry.get('api_key_env') or 'HUNYUAN3D_API_KEY'}.",
        )
    if adapter == "hunyuan" and not (secret_id and secret_key):
        raise AdapterUnavailable(
            "No Tencent Cloud credentials for Hunyuan 3D",
            hint="Set TENCENTCLOUD_SECRET_ID and TENCENTCLOUD_SECRET_KEY.",
        )

    raw_scale = entry.get("scale") or 1.0
    if not is_finite_number(raw_scale) or float(raw_scale) <= 0:
        raise ConfigError(
            f"providers.cloud.{provider}.scale must be a positive finite number",
            hint=(
                "Cloud meshes often use metres: use 1000 for millimetres, "
                "then set a smaller value if the generated model is oversized."
            ),
        )
    scale = float(raw_scale)
    budget = float(timeout_s or entry.get("timeout_s") or 600)
    poll_interval = float(entry.get("poll_interval_s") or 3.0)
    mode = "multiview" if views else ("both" if prompt.strip() and image else ("image" if image else "text"))

    def work(job_id: str) -> dict[str, Any]:
        client = build_provider(
            provider,
            entry,
            api_key=api_key,
            secret_id=secret_id,
            secret_key=secret_key,
        )
        try:
            if views:
                task_id = client.submit_multiview(
                    views=[
                        (view, path.read_bytes(), _VIEW_SUFFIXES[path.suffix.lower()])
                        for view, path in views
                    ]
                )
            else:
                task_id = client.submit(
                    prompt=(prompt.strip() or None),
                    image=(image_path.read_bytes() if image_path else None),
                )
            rt.store.set_progress(job_id, 0.05, message=f"{provider} task {task_id}")
            deadline = time.monotonic() + budget
            task = None
            while True:
                task = client.poll(task_id)
                progress = max(5.0, min(float(task.progress or 5), 95.0)) / 100.0
                rt.store.set_progress(
                    job_id, progress, message=f"{provider}: {task.status}"
                )
                if task.status == "success":
                    break
                if task.status in {"failed", "cancelled"}:
                    raise AdapterUnavailable(
                        f"{provider} task {task.status}: {task.error or 'no detail'}",
                        hint="Check the provider dashboard and your credits.",
                        details={"task_id": task_id},
                    )
                if time.monotonic() >= deadline:
                    raise AdapterUnavailable(
                        f"{provider} task did not finish within {int(budget)} s",
                        hint="Raise providers.cloud.<id>.timeout_s and retry.",
                        details={"task_id": task_id},
                    )
                time.sleep(max(0.2, poll_interval))
            if not task.model_url:
                raise AdapterUnavailable(
                    f"{provider} finished without a model URL",
                    details={"task_id": task_id},
                )
            raw, suffix = download_model(task.model_url)
            stl = to_stl(raw, suffix, scale=scale)
            staging = rt.workspace.safe_path(f"cache/cloud/{job_id}", create_parents=True)
            stl_path = staging / "model.stl"
            atomic_write_bytes(stl_path, stl, mode=0o644)
            artifacts = {"model.stl": stl_path}
            if suffix != ".stl":
                original = staging / f"model{suffix}"
                atomic_write_bytes(original, raw, mode=0o644)
                artifacts[f"model{suffix}"] = original
            for view, path in views:
                stored_view = staging / f"reference-{view}{path.suffix.lower()}"
                atomic_write_bytes(stored_view, path.read_bytes(), mode=0o644)
                artifacts[f"reference-{view}{path.suffix.lower()}"] = stored_view

            fit_info: dict[str, Any] = {}
            if fit_requested:
                raw_stl = staging / "source.stl"
                shutil.copyfile(stl_path, raw_stl)
                raw_bytes = stl_path.stat().st_size
                fit_dir = staging / "fit"
                fit_dir.mkdir(parents=True, exist_ok=True)
                fit_result = run_blender(
                    fit_script(
                        stl_path,
                        exact,
                        int(max_triangles),
                        max_dimension_mm=uniform,
                    ),
                    workdir=fit_dir,
                    image=image_path,
                    blender_path=rt.loaded.config.render.blender_path,
                    timeout_s=float(rt.loaded.config.render.timeout_s),
                    render="none",
                    save_blend=False,
                )
                fitted = fit_result.artifacts.get("model.stl")
                if not fit_result.ok or not fitted or not Path(fitted).is_file():
                    raise AdapterUnavailable(
                        f"{provider} generated a mesh, but the size fit failed",
                        hint="The raw mesh is retained in the job cache; retry with mesh_fit.",
                        details={"stderr_tail": fit_result.stderr[-1200:]},
                    )
                shutil.copyfile(fitted, stl_path)
                artifacts["source.stl"] = raw_stl
                fit_info = {
                    "mode": "uniform" if uniform else "exact",
                    "requested_size_mm": list(exact) if exact else None,
                    "max_dimension_mm": uniform or None,
                    "max_triangles": int(max_triangles),
                    "source_bytes": raw_bytes,
                    "checks": fit_result.checks,
                }

            checks = stats_for_stl(stl_path)
            checks["engine"] = f"cloud:{provider}"
            checks["provider_task"] = task_id
            if views_check:
                checks["views_check"] = views_check
            if views:
                checks["views"] = [view for view, _path in views]
            if fit_info:
                checks["fit"] = fit_info
            assets = AssetStore(rt.workspace)
            manifest = assets.create(name, kind="cloud")
            record = assets.add_revision(
                manifest["asset_id"],
                "# cloud generator: no script is produced\n",
                prompt=prompt,
                model=f"cloud:{provider}",
                modeler="cloud",
                usage={
                    "provider": provider,
                    "task_id": task_id,
                    "credits": task.credits,
                },
                checks=checks,
                reference=image_path,
                reference_meta=(
                    {
                        "source_path": str(image_path),
                        "mode": mode,
                        **(
                            {
                                "views": [
                                    {"view": view, "file": f"reference-{view}{path.suffix.lower()}",
                                     "source_path": str(path)}
                                    for view, path in views
                                ]
                            }
                            if views
                            else {}
                        ),
                    }
                    if image_path
                    else None
                ),
                artifacts=artifacts,
                kind="cloud",
                status="built",
            )
            viewer = _asset_viewer(
                rt,
                assets,
                assets.load(manifest["asset_id"]),
                selected=record["revision"],
            )
            return {
                "asset_id": manifest["asset_id"],
                "name": name,
                "revision": record["revision"],
                "provider": provider,
                "mode": mode,
                "views": [view for view, _path in views] or None,
                "task_id": task_id,
                "checks": checks,
                "artifacts": sorted(record.get("artifacts", {})),
                "fit": fit_info or None,
                **viewer,
            }
        finally:
            client.close()

    runner = rt.runner or JobRunner(rt.store)
    job = runner.submit(
        "cloud.generate",
        work,
        params={
            "provider": provider,
            "name": name,
            "mode": mode,
            "fit": fit_requested,
        },
        provider=provider,
    )
    return {
        "ok": True,
        "writes_performed": True,
        "job_id": job.id,
        "provider": provider,
        "adapter": adapter,
        "mode": mode,
        "views": [view for view, _path in views] or None,
        "fit_requested": fit_requested,
        "timeout_s": budget,
        "hint": "Poll job_status(job_id); on success open result.viewer_file or call model_preview(asset_id).",
    }


def generate_local(
    rt: Runtime,
    provider: str,
    name: str,
    confirm: str,
    prompt: str = "",
    image: str = "",
    timeout_s: int = 0,
) -> dict[str, Any]:
    name = validate_name(name)
    expected = f"LOCAL {name}"
    confirm_or_raise(confirm, expected)
    if not prompt.strip() and not image:
        raise InvalidArgument(
            "Provide prompt, image, or both",
            hint="Local providers are text-to-3D, image-to-3D, or both.",
        )

    entry = rt.loaded.config.providers.local.get(provider)
    if entry is None:
        raise InvalidArgument(
            f"Unknown local provider: {provider}",
            hint=(
                "Add providers.local.<id> to config.json with command/args; "
                "run `print3d config` to see the current file."
            ),
            details={"configured": sorted(rt.loaded.config.providers.local)},
        )
    if not entry.get("enabled", True):
        raise AdapterUnavailable(
            f"Local provider {provider!r} is disabled",
            hint="Set providers.local.<id>.enabled to true.",
        )

    mode = "both" if prompt.strip() and image else ("image" if image else "text")
    declared = str(entry.get("mode") or "both")
    if declared not in {"text", "image", "both"}:
        raise ConfigError(
            f"providers.local.{provider}.mode must be text, image or both",
            hint="Fix config.json and retry.",
        )
    if declared != "both" and declared != mode:
        raise InvalidArgument(
            f"Provider {provider!r} only supports {declared}-to-3D",
            hint=f"Pass {'prompt' if declared == 'text' else 'image'} instead.",
        )

    image_path: Path | None = None
    if image:
        image_path = _image_input(
            image, hint="Import the picture first (image import) or pass a valid path."
        )

    budget = float(timeout_s or entry.get("timeout_s") or LOCAL_GENERATION_TIMEOUT)
    if not math.isfinite(budget) or budget <= 0:
        raise InvalidArgument("timeout must be a positive finite number")

    def work(job_id: str) -> dict[str, Any]:
        outdir = rt.workspace.safe_path(f"cache/local/{job_id}", create_parents=True)
        result = run_local(
            provider,
            entry,
            prompt=prompt,
            image=image_path,
            outdir=outdir,
            name=name,
            mode=mode,
            timeout_s=budget,
        )
        if not result.ok or not result.mesh:
            raise AdapterUnavailable(
                result.error or f"Local provider {provider!r} failed",
                hint=result.hint,
                details={
                    "provider": provider,
                    "exit_code": result.exit_code,
                    "timed_out": result.timed_out,
                    "stdout_tail": result.stdout[-1500:],
                    "stderr_tail": result.stderr[-1500:],
                },
            )
        checks = stats_for_stl(result.mesh)
        checks["engine"] = f"local:{provider}"
        assets = AssetStore(rt.workspace)
        manifest = assets.create(name, kind="local")
        record = assets.add_revision(
            manifest["asset_id"],
            "# local generator: no script is produced\n",
            prompt=prompt,
            model=f"local:{provider}",
            modeler="local",
            usage={"command": result.command, "duration_s": round(result.duration_s, 2)},
            checks=checks,
            reference=image_path,
            reference_meta=(
                {"source_path": str(image_path), "mode": mode} if image_path else None
            ),
            artifacts={"model.stl": Path(result.mesh)},
            kind="local",
            status="built",
        )
        viewer = _asset_viewer(
            rt,
            assets,
            assets.load(manifest["asset_id"]),
            selected=record["revision"],
        )
        return {
            "asset_id": manifest["asset_id"],
            "name": name,
            "revision": record["revision"],
            "provider": provider,
            "mode": mode,
            "duration_s": round(result.duration_s, 2),
            "checks": checks,
            "artifacts": sorted(record.get("artifacts", {})),
            **viewer,
        }

    runner = rt.runner or JobRunner(rt.store)
    job = runner.submit(
        "local.generate",
        work,
        params={"provider": provider, "name": name, "mode": mode},
        provider=provider,
    )
    return {
        "ok": True,
        "writes_performed": True,
        "job_id": job.id,
        "provider": provider,
        "mode": mode,
        "timeout_s": budget,
        "hint": "Poll job_status(job_id); on success open result.viewer_file or call model_preview(asset_id).",
    }


def _option_int(value: Any, name: str, default: int) -> int:
    """Accept only whole seconds/counts: no silent 1.9 -> 1 truncation."""

    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise InvalidArgument(f"{name} must be a whole number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InvalidArgument(f"{name} must be a whole number") from None
    if not math.isfinite(number) or not number.is_integer():
        raise InvalidArgument(f"{name} must be a whole number", details={"value": value})
    if number < 0:
        raise InvalidArgument(f"{name} must not be negative", details={"value": value})
    return int(number)


def dispatch(
    rt: Runtime,
    action: str = "cloud",
    provider: str = "",
    name: str = "",
    confirm: str = "",
    prompt: str = "",
    image: str = "",
    images: list[Any] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Submit a cloud or local generation job through the grouped tool."""

    if action not in {"cloud", "local"}:
        raise InvalidArgument(
            f"unknown generate action {action!r}",
            hint="Use action=cloud|local.",
        )
    if options is not None and not isinstance(options, dict):
        raise InvalidArgument("invalid generate options: options must be an object")
    opts = dict(options or {})
    allowed = {"timeout_s"}
    if action == "cloud":
        allowed |= {"size_mm", "max_dimension_mm", "max_triangles", "verify_views"}
    unknown = sorted(set(opts) - allowed)
    if unknown:
        raise InvalidArgument(
            f"unknown {action} options: {', '.join(unknown)}",
            hint=f"Supported options: {', '.join(sorted(allowed))}.",
            details={"options": unknown},
        )
    timeout_s = _option_int(opts.pop("timeout_s", 0), "timeout_s", 0)
    if action == "cloud":
        size_mm = opts.pop("size_mm", None)
        try:
            max_dimension_mm = float(opts.pop("max_dimension_mm", 0.0))
        except (TypeError, ValueError) as exc:
            raise InvalidArgument(f"invalid generate options: {exc}") from None
        if not math.isfinite(max_dimension_mm) or max_dimension_mm < 0:
            raise InvalidArgument(
                "max_dimension_mm must be a finite non-negative number",
                details={"value": max_dimension_mm},
            )
        max_triangles = _option_int(
            opts.pop("max_triangles", DEFAULT_MAX_TRIANGLES),
            "max_triangles",
            DEFAULT_MAX_TRIANGLES,
        )
        verify_views = opts.pop("verify_views", True)
        if not isinstance(verify_views, bool):
            raise InvalidArgument("verify_views must be true or false")

    if action == "cloud":
        return generate_cloud(
            rt,
            provider,
            name,
            confirm,
            prompt=prompt,
            image=image,
            images=images,
            verify_views=verify_views,
            timeout_s=timeout_s,
            size_mm=size_mm,
            max_dimension_mm=max_dimension_mm,
            max_triangles=max_triangles,
        )
    return generate_local(
        rt,
        provider,
        name,
        confirm,
        prompt=prompt,
        image=image,
        timeout_s=timeout_s,
    )


def scene_attach(
    rt: Runtime, script: str, port: int, *, confirm: str = ""
) -> dict[str, Any]:
    issues = check_blender_script(script) if script else []
    errors = [issue.as_dict() for issue in issues if issue.severity == "error"]
    if errors:
        raise InvalidArgument(
            "The bpy script failed safety checks; nothing was executed",
            details={"issues": errors},
        )
    if script:
        confirm_or_raise(confirm, f"ATTACH {port}")
    info = blender_attach.probe(port=port)
    if not script:
        return {**info, "action": "attach", "writes_performed": False}
    if not info.get("available"):
        return {
            **info,
            "ok": False,
            "action": "attach",
            "writes_performed": False,
        }
    shot = rt.workspace.safe_path(
        f"cache/blender_attach/{secrets.token_hex(4)}.png", create_parents=True
    )
    reply = blender_attach.execute(
        script, port=port, timeout=30, screenshot=str(shot)
    )
    screenshot = reply.get("screenshot")
    return {
        "ok": bool(reply.get("ok")),
        "writes_performed": True,
        "action": "attach",
        "version": reply.get("version"),
        "result": reply.get("result"),
        "objects": reply.get("objects") or [],
        "screenshot": (
            str(Path(screenshot).relative_to(rt.workspace.root))
            if screenshot and Path(screenshot).is_relative_to(rt.workspace.root)
            else screenshot
        ),
        "error": reply.get("error"),
        "policy_warnings": [issue.as_dict() for issue in issues],
    }


def scene_rollback(
    rt: Runtime, asset_id: str, revision: str, *, confirm: str = ""
) -> dict[str, Any]:
    confirm_or_raise(confirm, f"ROLLBACK {asset_id}")
    assets = AssetStore(rt.workspace)
    target = revision or assets.latest_revision(assets.load(asset_id))
    if not target:
        raise InvalidArgument(f"Asset {asset_id} has no revisions")
    restored = assets.rollback(asset_id, target)
    return {
        "ok": True,
        "writes_performed": True,
        "action": "rollback",
        **restored,
        "hint": "model_preview and blender_scene inspect now use the restored revision.",
    }


def scene_inspect(rt: Runtime, asset_id: str, revision: str) -> dict[str, Any]:
    assets = AssetStore(rt.workspace)
    manifest = assets.load(asset_id)
    target = revision or assets.latest_revision(manifest)
    record = next(
        (
            item
            for item in manifest.get("revisions", [])
            if item.get("revision") == target
        ),
        {},
    )
    return {
        "ok": True,
        "writes_performed": False,
        "action": "inspect",
        "asset_id": asset_id,
        "revision": target,
        "status": record.get("status"),
        "build": record.get("build"),
        "checks": (record.get("build") or {}).get("checks"),
        "facts": (record.get("build") or {}).get("facts"),
        "render": (record.get("build") or {}).get("render"),
        "artifacts": record.get("artifacts") or {},
        "spec": record.get("spec"),
        "viewer_file": record.get("viewer"),
    }


def scene_ops() -> dict[str, Any]:
    verbs = op_catalog()
    return {
        "ok": True,
        "writes_performed": False,
        "action": "ops",
        "count": len(verbs),
        "ops": verbs,
        "hint": (
            "Pass these objects as ops=[...] to action='build' or action='attach'. "
            "Units are millimetres; each verb takes the keys listed."
        ),
    }


def _build_script(script: str, ops: list[dict[str, Any]] | None, action: str) -> str:
    """Resolve the two build inputs: a raw bpy script, or a reviewed op program."""

    if ops is None:
        return script
    if action not in {"build", "attach"}:
        raise InvalidArgument(
            f"ops= is only for action=build or action=attach, not {action!r}",
            hint="Call blender_scene(action='ops') to list the operation vocabulary.",
        )
    if script:
        raise InvalidArgument(
            "Pass script= or ops=, not both",
            hint="ops= compiles to the same bpy script; use script= only for raw bpy.",
        )
    return compile_program(ops)


def _reference_preamble(entries: list[tuple[str, Path]]) -> str:
    """Blender snippet that adds the reference views as viewport image empties.

    Empties are visual references only: they never join the geometry, the
    boolean operations or the exports.  Failures are reported, never raised, so
    a missing image cannot break the build.
    """

    references = "\n".join(f"    ({view!r}, {str(path)!r})," for view, path in entries)
    return (
        "# Print3D reference views: viewport-only image empties (not geometry).\n"
        "_P3D_REFERENCES = [\n"
        f"{references}\n"
        "]\n"
        "try:\n"
        "    import bpy as _p3d_bpy\n"
        "    for _p3d_view, _p3d_path in _P3D_REFERENCES:\n"
        "        _p3d_img = _p3d_bpy.data.images.load(_p3d_path, check_existing=True)\n"
        "        _p3d_empty = _p3d_bpy.data.objects.new(f\"reference_{_p3d_view}\", None)\n"
        "        _p3d_empty.empty_display_type = \"IMAGE\"\n"
        "        _p3d_empty.empty_display_size = 1.0\n"
        "        try:\n"
        "            _p3d_empty.data = _p3d_img\n"
        "        except Exception:\n"
        "            _p3d_empty.empty_image = _p3d_img\n"
        "        _p3d_bpy.context.scene.collection.objects.link(_p3d_empty)\n"
        "except Exception as _p3d_error:\n"
        "    print(f\"Print3D: reference views were not added: {_p3d_error}\")\n"
        "\n\n"
    )


def _background_build_work(
    build: Callable[..., dict[str, Any]],
    runner: JobRunner,
    script: str,
    confirm: str,
    *,
    name: str,
    asset_id: str,
    image: str,
    blender_path: str,
    timeout_s: int,
    spec: dict[str, Any] | None,
    render: str,
    save_blend: bool,
    route: dict[str, Any] | None,
    images: list[Any] | None = None,
) -> Callable[[str], dict[str, Any]]:
    """Wrap a Blender build so a background job can be cancelled and reported."""

    def work(worker_job_id: str) -> dict[str, Any]:
        result = build(
            script,
            confirm,
            name=name,
            asset_id=asset_id,
            image=image,
            blender_path=blender_path,
            timeout_s=timeout_s,
            spec=spec,
            render=render,
            save_blend=save_blend,
            route=route,
            images=images,
            cancel=runner.event(worker_job_id),
        )
        if not result.get("ok"):
            error = result.get("error")
            if isinstance(error, dict):
                message = str(error.get("message") or "Blender build failed")
                hint = error.get("hint")
            else:
                message = str(error or "Blender build failed")
                hint = result.get("hint")
            raise Print3DError(message, hint=hint)
        return result

    return work


def scene_dispatch(
    rt: Runtime,
    build: Callable[..., dict[str, Any]],
    action: str = "build",
    script: str = "",
    ops: list[dict[str, Any]] | None = None,
    name: str = "",
    asset_id: str = "",
    confirm: str = "",
    image: str = "",
    blender_path: str = "",
    timeout_s: int = 0,
    render: str = "",
    save_blend: bool = True,
    spec: dict[str, Any] | None = None,
    revision: str = "",
    port: int = blender_attach.DEFAULT_PORT,
    background: bool = False,
    job_id: str = "",
    route: dict[str, Any] | None = None,
    images: list[Any] | None = None,
) -> dict[str, Any]:
    if images and action != "build":
        raise InvalidArgument("images only apply to action=build")
    if action == "ops":
        return scene_ops()
    if action == "cancel":
        if not job_id:
            raise InvalidArgument("action=cancel needs job_id")
        confirm_or_raise(confirm, f"CANCEL {job_id}")
        job = rt.store.load(job_id)
        if job.kind != "blender.build":
            raise InvalidArgument(f"job {job_id} is not a Blender build ({job.kind})")
        runner = rt.runner or JobRunner(rt.store)
        if not runner.cancel(job_id):
            raise InvalidArgument(
                f"job {job_id} is not cancellable (already finished or not owned by this server)"
            )
        return {
            "ok": True,
            "writes_performed": False,
            "job_id": job_id,
            "state": "cancelling",
            "hint": "Poll job_status; the Blender process is killed and the revision marked failed.",
        }
    script = _build_script(script, ops, action)
    if action == "build":
        if not background:
            return build(
                script,
                confirm,
                name=name,
                asset_id=asset_id,
                image=image,
                blender_path=blender_path,
                timeout_s=timeout_s,
                spec=spec,
                render=render,
                save_blend=save_blend,
                route=route,
                images=images,
            )

        runner = rt.runner or JobRunner(rt.store)
        rt.runner = runner
        job = runner.submit(
            "blender.build",
            _background_build_work(
                build,
                runner,
                script,
                confirm,
                name=name,
                asset_id=asset_id,
                image=image,
                blender_path=blender_path,
                timeout_s=timeout_s,
                spec=spec,
                render=render,
                save_blend=save_blend,
                route=route,
                images=images,
            ),
            params={"asset_id": asset_id, "name": name, "revision": revision},
        )
        return {
            "ok": True,
            "writes_performed": False,
            "job_id": job.id,
            "asset_id": asset_id or None,
            "hint": (
                f"Poll job_status({job.id}). Cancel with "
                f"blender_scene(action='cancel', job_id='{job.id}', confirm='CANCEL {job.id}')."
            ),
        }
    if action == "attach":
        return scene_attach(rt, script, port, confirm=confirm)
    if action == "rollback":
        return scene_rollback(rt, asset_id, revision, confirm=confirm)
    if action == "inspect":
        return scene_inspect(rt, asset_id, revision)
    raise InvalidArgument(
        f"unknown blender action {action!r}",
        hint="Use action=build|attach|rollback|inspect|ops|cancel.",
    )


def register(server: FastMCP, rt: Runtime) -> None:
    _register_blender_run(server, rt)
    _register_mesh_fit(server, rt)
    _register_generate(server, rt)


def _register_blender_run(server: FastMCP, rt: Runtime) -> None:
        def blender_run(
            script: str,
            confirm: str,
            name: str = "",
            asset_id: str = "",
            image: str = "",
            blender_path: str = "",
            timeout_s: int = 0,
            spec: dict[str, Any] | None = None,
            render: str = "",
            save_blend: bool = True,
            cancel: threading.Event | None = None,
            route: dict[str, Any] | None = None,
            images: list[Any] | None = None,
        ) -> dict[str, Any]:
            try:
                token = validate_asset_id(asset_id) if asset_id else validate_name(name)
                expected = f"BLENDER {token}"
                confirm_or_raise(confirm, expected)

                render_options = render_spec(render) if render else None
                issues = check_blender_script(script)
                errors = [issue.as_dict() for issue in issues if issue.severity == "error"]
                if errors:
                    raise InvalidArgument(
                        "The bpy script failed safety checks; nothing was executed",
                        details={"issues": errors},
                    )

                assets = AssetStore(rt.workspace)
                manifest = assets.load(asset_id) if asset_id else assets.create(name, kind="blender")
                if manifest.get("kind") != "blender":
                    raise InvalidArgument(
                        f"Asset {manifest['asset_id']} was built with {manifest.get('kind') or 'build123d'}",
                        hint="Use model_write/model_build for build123d assets, or pass name= to create a new Blender asset.",
                    )

                image_path: Path | None = None
                if image:
                    image_path = _image_input(
                        image, hint="Pass a PNG/JPEG/WebP path or omit image=."
                    )
                view_entries: list[tuple[str, Path]] = []
                if images:
                    if image:
                        raise InvalidArgument(
                            "Pass either image (one reference) or images (2-4 views), not both",
                            hint="Use images=[front, left, back, right] with view names, or image= for one picture.",
                        )
                    try:
                        wanted = normalise_views(images)
                    except ValueError as exc:
                        raise InvalidArgument(
                            str(exc),
                            hint="Use the same view names as generate(images=...): front, left, back, right (front required).",
                        ) from exc
                    for view, raw in wanted:
                        try:
                            view_path = rt.workspace.safe_path(raw, must_exist=True)
                        except Print3DError:
                            view_path = _image_input(
                                raw,
                                hint=(
                                    "Pass a workspace-relative path or call "
                                    "image(action='import') first."
                                ),
                            )
                        if view_path.suffix.lower() not in _VIEW_SUFFIXES:
                            raise InvalidArgument(
                                f"reference view {view!r} must be a PNG, JPEG or WebP image",
                                details={"path": raw},
                            )
                        if view_path.stat().st_size > MAX_IMAGE_BYTES:
                            raise InvalidArgument(
                                f"The reference view {view_path.name} is larger than 12 MB"
                            )
                        view_entries.append((view, view_path))
                    image_path = view_entries[0][1]

                checks = summarise(issues)
                spec_doc = normalise_spec(spec) if spec else None
                try:
                    route_record = normalise_route(route)
                except ValueError as exc:
                    raise InvalidArgument(
                        str(exc),
                        hint="Pass the record field returned by route as route=.",
                    ) from exc
                record = assets.add_revision(
                    manifest["asset_id"],
                    script,
                    prompt="",
                    model="blender",
                    modeler="blender",
                    checks={"policy": checks},
                    reference=image_path,
                    reference_meta=(
                        {
                            "source_path": rt.workspace.rel(image_path),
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
                        if view_entries
                        else ({"source_path": str(image_path)} if image_path else None)
                    ),
                    artifacts={
                        f"reference-{view}{path.suffix.lower()}": path
                        for view, path in view_entries
                    }
                    or None,
                    spec=spec_doc,
                    kind="blender",
                    route=route_record,
                )
                revision = record["revision"]
                render_config = rt.loaded.config.render
                workdir = rt.workspace.safe_path(
                    f"cache/blender/{manifest['asset_id']}_{revision}_{secrets.token_hex(4)}",
                    create_parents=True,
                )
                try:
                    result = run_blender(
                        _reference_preamble(view_entries) + script
                        if view_entries
                        else script,
                        workdir=workdir,
                        image=image_path,
                        blender_path=blender_path or render_config.blender_path,
                        timeout_s=float(timeout_s or render_config.timeout_s),
                        render=render_options or "views",
                        save_blend=save_blend,
                        cancel=cancel,
                    )
                except Print3DError as exc:
                    assets.fail_revision(
                        manifest["asset_id"], revision, error=exc.message, hint=exc.hint
                    )
                    return {
                        **tool_error(exc),
                        "writes_performed": True,
                        "asset_id": manifest["asset_id"],
                        "revision": revision,
                    }

                if not result.ok:
                    assets.fail_revision(
                        manifest["asset_id"],
                        revision,
                        error=result.error or "Blender build failed",
                        hint=result.hint,
                        build=result.to_dict(),
                    )
                    return {
                        "ok": False,
                        "writes_performed": True,
                        "asset_id": manifest["asset_id"],
                        "revision": revision,
                        **result.to_dict(),
                        "stdout_tail": result.stdout[-1500:],
                        "stderr_tail": result.stderr[-1500:],
                        "hint": (
                            "Read stderr_tail, fix scene.py, then call blender_scene(action='build') again "
                            "with asset_id to add the next revision."
                        ),
                    }

                stored: dict[str, Path] = {}
                for stored_name, value in result.artifacts.items():
                    path = Path(value)
                    if path.is_file():
                        stored[Path(stored_name).name] = path
                assets.record_build(
                    manifest["asset_id"],
                    revision,
                    build=result.to_dict(),
                    artifacts=stored,
                    status="built",
                )

                stl_path = Path(
                    stored.get("model.stl")
                    or assets.revision_dir(manifest["asset_id"], revision) / "model.stl"
                )
                pkg = evidence(stl_path, checks=result.checks, spec=spec_doc)
                viewer = _asset_viewer(
                    rt,
                    assets,
                    assets.load(manifest["asset_id"]),
                    selected=revision,
                )
                routing = None
                if route_record:
                    latest = assets.revision_record(assets.load(manifest["asset_id"]), revision)
                    routing = route_check(latest)
                return {
                    "ok": True,
                    "writes_performed": True,
                    "asset_id": manifest["asset_id"],
                    "revision": revision,
                    **result.to_dict(),
                    "artifacts": sorted(stored),
                    "stdout_tail": result.stdout[-1500:],
                    "stderr_tail": result.stderr[-1500:],
                    "evidence": pkg,
                    "route": record.get("route") or {},
                    **({"route_check": routing} if routing else {}),
                    **viewer,
                    "hint": (
                        "Review evidence and checks, open viewer_file, or call model_preview. "
                        "Render images are listed in artifacts; pass spec= to have declared "
                        "dimensions checked against the built mesh."
                    ),
                }
            except Print3DError as exc:
                return tool_error(exc)

        @server.tool(
            name="blender_scene",
            description=(
                "Blender entry point: action=build|attach|rollback|inspect|ops|cancel. build "
                "is the headless pipeline (script/confirm/spec/render/save_blend arguments); "
                "background=True submits it as a job and returns job_id, and action='cancel' "
                "with confirm='CANCEL <job_id>' stops that job's process. Pass "
                "script= for raw bpy, or ops=[{...}, ...] for a reviewed operation program "
                "that compiles to the same bpy script; action='ops' lists the verbs, their "
                "keys and examples. attach pings the optional GUI bridge on "
                "127.0.0.1:9876 (install blender_addon.py in Blender); without a "
                "script it is a read-only probe, with script/ops it runs in the live "
                "session and needs confirm='ATTACH <port>'. rollback re-opens an "
                "earlier revision and closes later built ones; confirm must be "
                "'ROLLBACK <asset_id>'. inspect returns a revision's facts, checks "
                "and render evidence without doing work. Optional route= stores the "
                "decision from the route tool and the result then reports a "
                "route_check against the built scene. Optional images= attaches 2-4 "
                "reference views (front, left, back, right; front required): each is "
                "stored on the revision and added to the scene as a viewport-only image "
                "empty, never as geometry."
            ),
        )
        def blender_scene(
            action: str = "build",
            script: str = "",
            ops: list[dict[str, Any]] | None = None,
            name: str = "",
            asset_id: str = "",
            confirm: str = "",
            image: str = "",
            blender_path: str = "",
            timeout_s: int = 0,
            render: str = "",
            save_blend: bool = True,
            spec: dict[str, Any] | None = None,
            revision: str = "",
            port: int = blender_attach.DEFAULT_PORT,
            background: bool = False,
            job_id: str = "",
            route: dict[str, Any] | None = None,
            images: list[Any] | None = None,
        ) -> dict[str, Any]:
            return scene_dispatch(
                rt,
                blender_run,
                action,
                script=script,
                ops=ops,
                name=name,
                asset_id=asset_id,
                confirm=confirm,
                image=image,
                blender_path=blender_path,
                timeout_s=timeout_s,
                render=render,
                save_blend=save_blend,
                spec=spec,
                revision=revision,
                port=port,
                background=background,
                job_id=job_id,
                route=route,
                images=images,
            )



def _register_mesh_fit(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="mesh_fit",
            description=(
                "Fit an existing STL/GLB/OBJ mesh to a real millimetre size and turn "
                "it into a versioned Print3D asset. This is the finishing step for "
                "image-to-3D: keep the generated shape, repair it, scale it, seat it on "
                "z=0, centre it, decimate to a preview-friendly triangle budget, then "
                "export STL/GLB and a named viewer. Sizing is explicit: pass "
                "size_mm=[x,y,z] for an exact envelope (non-uniform scale), or "
                "max_dimension_mm=<longest side> to scale uniformly and preserve the "
                "image proportions. Pass source= for a file path, or asset_id= (plus "
                "optional revision=) to use an asset's stored model.stl. WRITES files "
                "and runs Blender: confirm must be exactly 'FIT <name>'."
            ),
        )
        def mesh_fit(
            name: str,
            confirm: str,
            size_mm: list[float] | None = None,
            max_dimension_mm: float = 0.0,
            source: str = "",
            asset_id: str = "",
            revision: str = "",
            max_triangles: int = DEFAULT_MAX_TRIANGLES,
            image: str = "",
            blender_path: str = "",
            timeout_s: int = 0,
        ) -> dict[str, Any]:
            name = validate_name(name)
            expected = f"FIT {name}"
            confirm_or_raise(confirm, expected)
            if bool(source) == bool(asset_id):
                raise InvalidArgument(
                    "Pass exactly one of source= or asset_id=",
                    hint="source= is a STL/GLB/OBJ path; asset_id= fits a stored asset revision.",
                )
            try:
                exact, uniform = target_spec(size_mm, max_dimension_mm)
            except ValueError as exc:
                raise InvalidArgument(
                    str(exc),
                    hint="Use size_mm=[x,y,z] for an exact envelope, or max_dimension_mm for uniform scaling.",
                ) from None
            if not 1_000 <= int(max_triangles) <= 400_000:
                raise InvalidArgument(
                    "max_triangles must be between 1000 and 400000",
                    details={"max_triangles": max_triangles},
                )

            assets = AssetStore(rt.workspace)
            origin: dict[str, Any]
            if asset_id:
                source_asset = assets.load(validate_asset_id(asset_id))
                chosen = revision or assets.latest_revision(source_asset)
                known = {item.get("revision") for item in source_asset.get("revisions", [])}
                if not chosen or chosen not in known:
                    raise NotFound(
                        f"Revision {revision!r} not found on {source_asset['asset_id']}",
                        details={"available": sorted(v for v in known if v)},
                    )
                source_path = assets.revision_dir(source_asset["asset_id"], chosen) / "model.stl"
                if not source_path.is_file():
                    raise NotFound(
                        f"Stored model.stl not found for {source_asset['asset_id']} {chosen}",
                        hint="Fit the source file directly with source= instead.",
                    )
                origin = {
                    "asset_id": source_asset["asset_id"],
                    "revision": chosen,
                    "name": source_asset.get("name", ""),
                }
            else:
                source_path = Path(source).expanduser().resolve()
                if not source_path.is_file():
                    raise NotFound(
                        f"Mesh not found: {source_path}",
                        hint="Pass an existing .stl, .glb, .gltf or .obj file.",
                    )
                if source_path.suffix.lower() not in SUPPORTED_SUFFIXES:
                    raise InvalidArgument(
                        f"Unsupported mesh format: {source_path.suffix or '(none)'}",
                        hint="Supported: " + ", ".join(sorted(SUPPORTED_SUFFIXES)),
                    )
                origin = {"path": str(source_path)}

            script = fit_script(
                source_path,
                exact,
                int(max_triangles),
                max_dimension_mm=uniform,
            )
            issues = check_blender_script(script)
            errors = [issue.as_dict() for issue in issues if issue.severity == "error"]
            if errors:
                raise InvalidArgument(
                    "The generated fit script failed safety checks; nothing was executed",
                    details={"issues": errors},
                )

            image_path: Path | None = None
            if image:
                image_path = _image_input(
                    image, hint="Pass a PNG/JPEG/WebP path or omit image=."
                )

            manifest = assets.create(name, kind="blender")
            record = assets.add_revision(
                manifest["asset_id"],
                script,
                prompt=(
                    f"Fit {source_path.name} to "
                    + (
                        f"{exact[0]:g} × {exact[1]:g} × {exact[2]:g} mm"
                        if exact
                        else f"a {uniform:g} mm longest side (uniform)"
                    )
                    + f" with at most {int(max_triangles)} triangles"
                ),
                model="mesh_fit",
                modeler="mesh_fit",
                checks={"policy": summarise(issues)},
                reference=image_path,
                reference_meta={"source_path": str(image_path)} if image_path else None,
                kind="blender",
            )
            revision = record["revision"]
            render_config = rt.loaded.config.render
            workdir = rt.workspace.safe_path(
                f"cache/mesh_fit/{manifest['asset_id']}_{revision}_{secrets.token_hex(4)}",
                create_parents=True,
            )
            try:
                result = run_blender(
                    script,
                    workdir=workdir,
                    image=image_path,
                    blender_path=blender_path or render_config.blender_path,
                    timeout_s=float(timeout_s or render_config.timeout_s),
                    render="none",
                    save_blend=False,
                )
            except Exception as exc:
                assets.fail_revision(
                    manifest["asset_id"],
                    revision,
                    error=str(exc) or exc.__class__.__name__,
                    hint=getattr(exc, "hint", None),
                )
                raise

            stored: dict[str, Path] = {}
            if not result.ok:
                # A failed Blender run may still leave a partial STL behind.  Recording
                # it as a build would let the failure shadow the last usable revision.
                assets.fail_revision(
                    manifest["asset_id"],
                    revision,
                    error=result.error or "Blender mesh fit failed",
                    hint=result.hint,
                    build=result.to_dict(),
                )
            else:
                for stored_name, value in result.artifacts.items():
                    path = Path(value)
                    if path.is_file():
                        stored[Path(stored_name).name] = path
                if stored:
                    assets.record_build(
                        manifest["asset_id"],
                        revision,
                        build=result.to_dict(),
                        artifacts=stored,
                    )

            viewer: dict[str, Any] = {}
            accuracy: dict[str, Any] | None = None
            aspect: dict[str, Any] | None = None
            if result.ok:
                stl_path = assets.revision_dir(manifest["asset_id"], revision) / "model.stl"
                if stl_path.is_file():
                    try:
                        accuracy = evidence(
                            stl_path,
                            checks=result.checks,
                            spec=size_spec(exact, uniform),
                        )
                    except Exception as exc:  # evidence failure must not hide built geometry
                        accuracy = {
                            "verdict": "needs_evidence",
                            "error": str(exc) or exc.__class__.__name__,
                        }
                    if image:
                        try:
                            aspect = aspect_evidence(
                                stl_path,
                                rt.workspace.safe_path(image, must_exist=True),
                                rt.workspace.safe_path(
                                    "cache/masks/"
                                    f"{manifest['asset_id']}_{revision}_aspect.png",
                                    create_parents=True,
                                ),
                            )
                        except Exception as exc:  # proportion evidence is advisory
                            aspect = {
                                "verdict": "needs_evidence",
                                "error": str(exc) or exc.__class__.__name__,
                            }
                viewer = _asset_viewer(
                    rt,
                    assets,
                    assets.load(manifest["asset_id"]),
                    selected=revision,
                )

            if not result.ok:
                hint = "Read stderr_tail, check the source mesh, then call mesh_fit again."
            elif accuracy and accuracy.get("verdict") == "fail":
                hint = (
                    "The fitted mesh failed the automatic accuracy gate: read accuracy.spec "
                    "for the size deviation, then refit or fix the source mesh."
                )
            else:
                hint = (
                    "Open viewer_file to inspect the fitted mesh; accuracy already ran "
                    "geometry/printability checks. Use model_likeness for the reference view."
                )
                if aspect and aspect.get("verdict") == "warn":
                    hint = (
                        "The fitted proportions drifted from the reference picture: read "
                        "aspect.reference_ratio and aspect.model_ratio, then refit with "
                        "size_mm=[x,y,z] or treat the result as silhouette evidence only."
                    )
            return {
                "ok": result.ok,
                "writes_performed": True,
                "asset_id": manifest["asset_id"],
                "revision": revision,
                "engine": "blender",
                "source": origin,
                "requested_size_mm": list(exact) if exact else None,
                "max_dimension_mm": uniform or None,
                "max_triangles": int(max_triangles),
                "exit_code": result.exit_code,
                "duration_s": round(result.duration_s, 2),
                "timed_out": result.timed_out,
                "checks": result.checks,
                "accuracy": accuracy,
                "aspect": aspect,
                "artifacts": sorted(stored),
                "error": result.error,
                "stdout_tail": result.stdout[-1500:],
                "stderr_tail": result.stderr[-1500:],
                **viewer,
                "hint": hint,
            }


def _register_generate(server: FastMCP, rt: Runtime) -> None:
        @server.tool(
            name="generate",
            description=(
                "Cloud/local generation entry point: action=cloud|local. Provider and "
                "prompt/image are required, or images=[2-4 views: front required, "
                "then left/back/right] for multiview (tripo and hunyuan adapters; "
                "hunyuan_openai has no multiview API). images cannot be combined "
                "with prompt/image. Cloud accepts options={size_mm, max_dimension_mm, "
                "max_triangles, timeout_s}, local accepts options={timeout_s}. "
                "confirm='CLOUD <name>'|'LOCAL <name>'. Returns a job_id."
            ),
        )
        def generate(
            action: str = "cloud",
            provider: str = "",
            name: str = "",
            confirm: str = "",
            prompt: str = "",
            image: str = "",
            images: list[Any] | None = None,
            options: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            return dispatch(
                rt,
                action,
                provider,
                name,
                confirm,
                prompt=prompt,
                image=image,
                images=images,
                options=options,
            )
