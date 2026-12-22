"""MCP tools: catalog."""

from __future__ import annotations

import json
import shutil
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..assets import AssetStore, validate_asset_id
from ..errors import (
    InvalidArgument,
    NotFound,
)
from ..jobs import sha256_file
from ..runtime import Runtime, job_payload
from ..viewer import (
    viewer_alias_path,
)
from .common import confirm_or_raise, load_asset, tool_payload, written_revision


def asset_export(
    rt: Runtime,
    asset_id: str,
    confirm: str,
    revision: str = "",
    artifact: str = "stl",
    out_path: str = "",
) -> dict[str, Any]:
    validate_asset_id(asset_id)
    expected = f"EXPORT {asset_id}"
    confirm_or_raise(confirm, expected)
    # Scripts are diagnostics: a pending revision still has one.  Built files
    # are geometry and go through the stricter predicate.
    assets, manifest, target = written_revision(
        rt,
        asset_id,
        revision,
        latest="written" if artifact == "script" else "usable",
        no_revisions_hint=None,
    )
    record = (
        assets.require_readable(manifest, target)
        if artifact == "script"
        else assets.require_geometry(manifest, target, not_found=True)
    )
    directory = assets.revision_dir(asset_id, target)
    name = str(manifest.get("name") or asset_id)

    if artifact == "script":
        source = directory / "model.py"
        suffix = ".py"
    elif artifact in {"stl", "step"}:
        stored = f"model.{artifact}"
        if stored not in (record.get("artifacts") or {}):
            raise NotFound(
                f"Revision {target} has no {artifact} artifact",
                hint=f"Call model_build with asset_id {asset_id!r} first.",
            )
        source = directory / stored
        suffix = f".{artifact}"
    elif artifact in {"svg", "dxf"}:
        stored = f"drawing.{artifact}"
        if stored not in ((record.get("drawing") or {}).get("files") or {}):
            raise NotFound(
                f"Revision {target} has no {stored}",
                hint=f"Call model_drawing with asset_id {asset_id!r} first.",
            )
        source = directory / stored
        suffix = f".{artifact}"
    else:
        raise InvalidArgument(
            "artifact must be 'stl', 'step', 'script', 'svg' or 'dxf'",
            details={"artifact": artifact},
        )
    if not source.is_file():
        raise NotFound(f"Artifact missing on disk: {source}")

    if out_path:
        # Exports stay inside the workspace exports/ subtree: an LLM-supplied
        # path must not overwrite config.json, secrets.json or other workspace
        # manifests. safe_path resolves symlinks and '..' before this check.
        destination = rt.workspace.safe_path(out_path)
    else:
        destination = rt.workspace.safe_path(
            rt.workspace.root / "exports" / f"{name}-{target}{suffix}"
        )
    if not rt.workspace.rel(destination).startswith("exports/"):
        raise InvalidArgument(
            "out_path must be inside the workspace exports/ directory",
            hint="Use a relative path under exports/, for example exports/bracket.stl.",
            details={"path": out_path or str(destination), "exports": "exports/"},
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    destination.chmod(0o644)
    return tool_payload(
        writes=True,
        asset_id=asset_id,
        revision=target,
        artifact=artifact,
        path=str(destination),
        bytes=destination.stat().st_size,
        sha256=sha256_file(destination),
        hint=(
            "Open the sheet in a browser (svg) or a CAD/drawing tool (dxf)."
            if artifact in {"svg", "dxf"}
            else "Open the file in a slicer, or import it into the printer's web UI."
        ),
    )


def asset_list(rt: Runtime, limit: int = 20) -> dict[str, Any]:
    if not 1 <= int(limit) <= 200:
        raise InvalidArgument("limit must be between 1 and 200")
    return tool_payload(assets=AssetStore(rt.workspace).list(limit=int(limit)))


def dispatch(
    rt: Runtime,
    action: str = "list",
    asset_id: str = "",
    confirm: str = "",
    revision: str = "",
    artifact: str = "stl",
    out_path: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Dispatch one grouped asset action without registering legacy names."""

    if action == "list":
        return asset_list(rt, limit=limit)
    if action == "export":
        return asset_export(
            rt,
            asset_id,
            confirm,
            revision=revision,
            artifact=artifact,
            out_path=out_path,
        )
    raise InvalidArgument(
        f"unknown asset action {action!r}",
        hint="Use action=list|export.",
    )


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="model_show",
        description=(
            "Return one asset's manifest, revision history (prompt, model, geometry summary,"
            " STEP input, drawing files, viewer) and its stored script. The script is omitted"
            " by default; pass include_script=True to read it. history_limit keeps only the"
            " newest N revisions (0 = all); include_params=False omits the params block."
            " Read-only."
        ),
    )
    def model_show(
        asset_id: str,
        revision: str = "",
        include_script: bool = False,
        include_params: bool = True,
        history_limit: int = 0,
    ) -> dict[str, Any]:
        if history_limit < 0:
            raise InvalidArgument(
                "history_limit must be >= 0",
                hint="0 returns every revision; a positive number keeps the newest ones.",
                details={"history_limit": history_limit},
            )
        assets, manifest = load_asset(rt, asset_id)
        target = revision or assets.latest_revision(manifest)
        script = ""
        script_chars = 0
        params: dict[str, Any] = {}
        if target:
            _, script = assets.read_script(asset_id, target)
            script_chars = len(script)
            if not include_script:
                script = ""
            params_path = assets.revision_dir(asset_id, target) / "params.json"
            try:
                params = (
                    json.loads(params_path.read_text(encoding="utf-8"))
                    if params_path.is_file()
                    else {}
                )
            except (OSError, json.JSONDecodeError) as exc:
                raise InvalidArgument(f"Could not read {params_path.name}: {exc}") from exc
            if not isinstance(params, dict):
                raise InvalidArgument(f"{params_path.name} is not a JSON object")
        viewer_path = viewer_alias_path(
            assets.asset_dir(asset_id),
            name=str(manifest.get("name") or ""),
            asset_id=asset_id,
        )
        viewer_rel = rt.workspace.rel(viewer_path) if viewer_path.is_file() else None
        reference = (params.get("reference") or {}).get("file")
        params = {
            key: value
            for key, value in params.items()
            if key
            not in ("asset_id", "revision", "prompt", "model", "modeler", "created_at", "checks")
            and value != {}
        }
        build = params.get("build")
        if isinstance(build, dict):
            params["build"] = {
                key: value
                for key, value in build.items()
                if not (key in ("stdout", "stderr", "hint", "error", "error_code") and not value)
            }
        params_chars = len(json.dumps(params, ensure_ascii=False)) if params else 0
        revisions = [
            {
                "revision": item.get("revision"),
                "engine": item.get("kind") or manifest.get("kind") or "build123d",
                "created_at": item.get("created_at"),
                "checks": item.get("checks", {}),
                "build_ok": (item.get("build") or {}).get("ok"),
                "built": item.get("status") == "built" or bool((item.get("build") or {}).get("ok")),
                "bbox_mm": ((item.get("build") or {}).get("checks") or {}).get("bbox_mm"),
                "volume_mm3": ((item.get("build") or {}).get("checks") or {}).get("volume_mm3"),
                "volume_cm3": ((item.get("build") or {}).get("checks") or {}).get("volume_cm3"),
                "artifacts": sorted(item.get("artifacts", {})),
                "drawing": sorted((item.get("drawing") or {}).get("files") or {}),
                "input": (item.get("build") or {}).get("input"),
                "reference": (item.get("reference") or {}).get("file"),
                "prompt": item.get("prompt"),
                "model": item.get("model"),
                "modeler": item.get("modeler"),
                "viewer": viewer_rel,
            }
            for item in manifest.get("revisions", [])
        ]
        revisions_total = len(revisions)
        revisions_truncated = False
        if history_limit and revisions_total > history_limit:
            start = revisions_total - history_limit
            target_index = None
            if target:
                target_index = next(
                    (
                        index
                        for index, item in enumerate(revisions)
                        if item.get("revision") == target
                    ),
                    None,
                )
            if target_index is not None and target_index < start:
                # The selected revision is older than the newest window: keep it
                # plus the newest ``limit - 1`` revisions, capped at the limit.
                keep = (
                    [target_index]
                    if history_limit == 1
                    else [
                        target_index,
                        *range(revisions_total - (history_limit - 1), revisions_total),
                    ]
                )
                revisions = [revisions[index] for index in keep]
            else:
                revisions = revisions[start:]
            revisions_truncated = True
        payload = tool_payload(
            asset_id=asset_id,
            name=manifest.get("name"),
            revision=target,
            viewer=viewer_rel,
            revisions=revisions,
            script=script,
            params=params if include_params else {},
            reference=reference,
        )
        if history_limit:
            payload["revisions_total"] = revisions_total
            payload["revisions_truncated"] = revisions_truncated
        if not include_params:
            payload["params_chars"] = params_chars
            payload["params_omitted"] = True
        if not include_script:
            payload["script_chars"] = script_chars
            payload["script_hint"] = (
                "Script omitted; call model_show with include_script=True to read it."
            )
        return payload

    @server.tool(
        name="job_status",
        description=(
            "Look up one async job id (j_<timestamp>_<hex>): state, progress, timestamps,"
            " result, artifacts. Pass include_result=False to omit the result payload, or"
            " view='summary' to omit result/artifacts/params and report their sizes instead."
            " Read-only."
        ),
    )
    def job_status(job_id: str, include_result: bool = True, view: str = "full") -> dict[str, Any]:
        if not isinstance(job_id, str) or not job_id.strip():
            raise InvalidArgument(
                "job_id must be a non-empty string",
                hint="Use the id returned when the job was created.",
            )
        if view not in {"full", "summary"}:
            raise InvalidArgument(
                "view must be 'full' or 'summary'",
                hint="summary keeps state/timings and replaces the payloads with their sizes.",
                details={"view": view},
            )
        job = job_payload(rt.store.load(job_id.strip()))
        if view == "summary":
            result = job.pop("result", None)
            if result is not None:
                job["result_chars"] = len(json.dumps(result, ensure_ascii=False))
            params = job.pop("params", None)
            if params is not None:
                job["params_chars"] = len(json.dumps(params, ensure_ascii=False))
            artifacts = job.pop("artifacts", None)
            if artifacts is not None:
                job["artifacts_count"] = len(artifacts)
        elif not include_result:
            job.pop("result", None)
        return tool_payload(job=job)

    @server.tool(
        name="asset",
        description=(
            "Asset entry point: action=list|export. list shows assets and revision counts;"
            " export copies an artifact (stl/step/script/svg/dxf) inside the workspace,"
            " confirm='EXPORT <asset_id>'. Read-only unless exporting."
        ),
    )
    def asset(
        action: str = "list",
        asset_id: str = "",
        confirm: str = "",
        revision: str = "",
        artifact: str = "stl",
        out_path: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        return dispatch(
            rt,
            action,
            asset_id,
            confirm,
            revision=revision,
            artifact=artifact,
            out_path=out_path,
            limit=limit,
        )
