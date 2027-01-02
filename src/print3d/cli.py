"""Command line interface.

``print3d`` is the operator-facing surface: it starts the MCP server, prints
capabilities, and manages the workspace.  Every command prints JSON unless it
is a human-only convenience (``init``, ``serve``), so scripts can pipe it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from .errors import Print3DError, error_payload
from .jobs import JobStore
from .registry import builtin_registry
from .workspace import DEFAULT_WORKSPACE, Workspace

if TYPE_CHECKING:
    from .config import Secrets


def _print_json(data: Any) -> None:
    # flush=True so blocking commands (asset serve) emit their URL promptly
    # even when stdout is a pipe.
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str), flush=True)


def _workspace(args: argparse.Namespace) -> Workspace:
    return Workspace(args.workspace or DEFAULT_WORKSPACE)


def _load(args: argparse.Namespace) -> tuple[Workspace, Any, Secrets]:
    from .config import load_all

    ws = _workspace(args)
    loaded, secrets = load_all(path=args.config, workspace=ws.root)
    return ws, loaded, secrets


# --------------------------------------------------------------------------- #
# commands


def cmd_init(args: argparse.Namespace) -> int:
    from .config import load_all, write_config

    ws = _workspace(args)
    target = Path(args.config).expanduser() if args.config else ws.config_path
    if target.exists() and not args.force:
        print(f"config already exists: {target} (use --force to overwrite)", file=sys.stderr)
        return 1
    loaded, _ = load_all(path=None, workspace=ws.root)
    loaded.config.workspace = str(ws.root)
    loaded.path = target
    write_config(loaded, force=args.force)
    print(
        json.dumps(
            {
                "ok": True,
                "workspace": str(ws.root),
                "config": str(target),
                "created": True,
            }
        )
    )
    print(
        "next: run `print3d capabilities` to see what this machine can do; "
        "`print3d engines` lists modelling engines. API keys are only needed for "
        "cloud generation.",
        file=sys.stderr,
    )
    return 0


def cmd_capabilities(args: argparse.Namespace) -> int:
    from .capabilities import build_capabilities

    _, loaded, secrets = _load(args)
    _print_json(build_capabilities(loaded, secrets, builtin_registry(loaded)))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from .capabilities import build_system_status

    ws, loaded, secrets = _load(args)
    store = JobStore(ws)
    _print_json(build_system_status(loaded, secrets, ws, store, builtin_registry(loaded)))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .config import load_all
    from .doctor import doctor_from_error, run_doctor

    ws = _workspace(args)
    try:
        loaded, secrets = load_all(path=args.config, workspace=ws.root)
    except Print3DError as exc:
        _print_json(doctor_from_error(exc, ws))
        return 1
    report = run_doctor(loaded, secrets, ws, JobStore(ws), builtin_registry(loaded))
    _print_json(report)
    return 0 if report["ok"] else 1


def cmd_engines(args: argparse.Namespace) -> int:
    from .engine_setup import engine_rows, install_engine
    from .errors import InvalidArgument

    _, loaded, _ = _load(args)
    registry = builtin_registry(loaded)
    if getattr(args, "engines_action", None) == "install":
        if not args.name:
            raise InvalidArgument(
                "`print3d engines install` needs an engine name",
                hint="Run `print3d engines` to see the available engines.",
            )
        report = install_engine(loaded, registry, args.name)
    else:
        report = {
            "ok": True,
            "writes_performed": False,
            "engines": engine_rows(loaded, registry),
            "hint": (
                "Install or upgrade with `print3d engines install <name>` "
                "(build123d or sculta). FreeCAD is installed separately from "
                "https://www.freecad.org/downloads.php."
            ),
        }
    _print_json(report)
    return 0 if report["ok"] else 1


def cmd_install_mcp(args: argparse.Namespace) -> int:
    from .install import install, plan_clients

    if not args.client:
        rows = plan_clients(path=args.path)
        _print_json(
            {
                "ok": True,
                "write": args.write,
                "clients": rows,
                "hint": (
                    "Pass --client <id> --write to install. Without --write this is a dry run."
                    if not args.write
                    else "Pass --client <id> to choose which client config to change."
                ),
            }
        )
        return 0
    results = [
        install(
            client,
            path=args.path,
            write=args.write,
            remove=args.remove,
            force=args.force,
        )
        for client in args.client
    ]
    _print_json({"ok": True, "write": args.write, "results": results})
    return 0


def cmd_bundle(args: argparse.Namespace) -> int:
    from .bundle import build_bundle

    _print_json(build_bundle(args.out))
    return 0


def cmd_recipe(args: argparse.Namespace) -> int:
    from .recipes import RECIPES, list_recipes, render_recipe

    if args.recipe_command == "list":
        _print_json(list_recipes())
        return 0
    if args.recipe_command == "show":
        try:
            recipe = RECIPES[args.name]
        except KeyError:
            _print_json(
                {"ok": False, "error": error_payload(Print3DError(f"unknown recipe {args.name!r}"))}
            )
            return 2
        _print_json(
            {
                "ok": True,
                "name": recipe.name,
                "title": recipe.title,
                "description": recipe.description,
                "engine": recipe.engine,
                "params": recipe.params,
            }
        )
        return 0
    params = json.loads(args.params) if args.params else None
    _print_json(render_recipe(args.name, params))
    return 0


def cmd_skill(args: argparse.Namespace) -> int:
    from .skills import SKILLS, install_skill, read_skill

    if args.skill_command == "list":
        _print_json({"ok": True, "skills": list(SKILLS)})
        return 0
    if args.skill_command == "show":
        _print_json(read_skill(args.name))
        return 0
    dest = args.dest or str(Path.home() / ".dsh" / "skills")
    _print_json(install_skill(args.name, dest, force=args.force))
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    import asyncio

    from .server import Runtime, build_server
    from .tool_surface import check_surface

    check = bool(getattr(args, "check", False))
    runtime = Runtime.create(workspace=_workspace(args), config_path=args.config)
    # A consistency check has to see the whole surface: a filtered tier would
    # report every unregistered-in-this-tier tool as stale.
    tier = (
        "all" if check else (getattr(args, "tier", None) or runtime.loaded.config.server.tool_tier)
    )
    server = build_server(runtime, tier=tier, prefetch_cad=False)
    tools = sorted(asyncio.run(server.list_tools()), key=lambda t: t.name)
    payload: dict[str, Any] = {
        "ok": True,
        "tier": tier,
        "count": len(tools),
        "tools": [
            {"name": t.name, "description": t.description, "input_schema": t.inputSchema}
            for t in tools
        ],
    }
    if check:
        report = check_surface(
            (tool.name for tool in tools),
            {tool.name: tool.description or "" for tool in tools},
        )
        payload["check"] = report
        payload["ok"] = report["ok"]
        _print_json(payload)
        return 0 if report["ok"] else 1
    _print_json(payload)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import Runtime, serve

    runtime = Runtime.create(workspace=_workspace(args), config_path=args.config, recover_jobs=True)
    transport = "stdio" if args.stdio or not args.http else "http"
    serve(runtime, transport=transport, host=args.host, port=args.port, tier=args.tier)
    return 0


def cmd_job(args: argparse.Namespace) -> int:
    ws, _, _ = _load(args)
    store = JobStore(ws)
    if args.job_command == "list":
        _print_json(
            {
                "ok": True,
                "jobs": [j.to_dict() for j in store.list(limit=args.limit)],
            }
        )
        return 0
    job = store.load(args.job_id)
    _print_json({"ok": True, "job": job.to_dict()})
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    _, loaded, secrets = _load(args)
    # config.json holds env-var *names*, never key material; no redaction needed.
    _print_json(
        {
            "ok": True,
            "path": str(loaded.path) if loaded.path else None,
            "exists": loaded.exists,
            "config": loaded.config.model_dump(mode="json"),
            "warnings": loaded.warnings,
            "secrets": {
                "path": str(secrets.path) if secrets.path else None,
                "present": bool(secrets.path and secrets.path.exists()),
                "warnings": secrets.warnings,
            },
        }
    )
    return 0


def cmd_cad(args: argparse.Namespace) -> int:
    from .cad import run_script

    _, loaded, _ = _load(args)
    script = Path(args.script).expanduser()
    if not script.is_absolute():
        script = Path.cwd() / script
    workdir = Path(args.workdir).expanduser() if args.workdir else script.parent
    timeout = args.timeout or loaded.config.cad.timeout_s
    result = run_script(
        script,
        workdir=workdir,
        timeout_s=timeout,
        python=args.python or loaded.config.cad.python,
    )
    _print_json(result.to_dict())
    if not result.ok:
        print(
            result.hint or "the model did not build; see checks/stdout above",
            file=sys.stderr,
        )
    return 0 if result.ok else 1


def cmd_image(args: argparse.Namespace) -> int:
    from .images import ReferenceStore
    from .registry import builtin_registry

    ws, loaded, secrets = _load(args)
    configured = loaded.config.images
    provider_id = args.provider
    if not provider_id:
        provider_id = next(
            (name for name, item in sorted(configured.items()) if item.enabled), None
        )
    if not provider_id or provider_id not in configured:
        known = ", ".join(sorted(configured)) or "(none)"
        raise Print3DError(
            f"Unknown image provider: {provider_id or '(none)'}",
            hint=f"Configured image providers: {known}",
        )
    settings = configured[provider_id]
    key = secrets.provider_key(provider_id, api_key_env=settings.api_key_env)
    generator = builtin_registry().create(
        "image",
        settings.adapter,
        settings=settings.model_dump(),
        api_key=key,
        provider_id=provider_id,
    )
    image = generator.generate(args.prompt, size=args.size or settings.size)
    store = ReferenceStore(ws)
    meta = store.create(image, prompt=args.prompt, provider=provider_id, model=settings.model)
    image_path = store.directory(meta["reference_id"]) / meta["file"]
    if args.out:
        out = Path(args.out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(image.data)
    _print_json(
        {
            "ok": True,
            "reference_id": meta["reference_id"],
            "image_path": ws.rel(image_path),
            "provider": provider_id,
            "model": meta["model"],
            "size": meta["size"],
            "bytes": meta["bytes"],
            "sha256": meta["sha256"],
        }
    )
    return 0


def _built_revision(
    args: argparse.Namespace,
) -> tuple[Any, Any, dict[str, Any], str, Path]:
    """Load the requested asset revision and its built model.stl."""
    from .assets import AssetStore

    ws, _, _ = _load(args)
    assets = AssetStore(ws)
    manifest = assets.load(args.asset_id)
    target = args.revision or assets.latest_revision(manifest)
    if not target:
        raise Print3DError(
            f"Asset {args.asset_id} has no revisions", hint="Call model_write first."
        )
    stl = assets.revision_dir(args.asset_id, target) / "model.stl"
    if not stl.is_file():
        raise Print3DError(
            f"Revision {target} has no built model",
            hint="Call model_build (or `print3d cad run`) first.",
        )
    return ws, assets, manifest, target, stl


def _asset_payload(args: argparse.Namespace, revision: str, **fields: Any) -> dict[str, Any]:
    """Common head of an asset command result (ok, asset_id, revision)."""
    return {"ok": True, "asset_id": args.asset_id, "revision": revision, **fields}


def cmd_preview(args: argparse.Namespace) -> int:
    from .preview import DEFAULT_VIEWS, render_views

    ws, _, manifest, target, stl = _built_revision(args)
    views = tuple(item.strip().lower() for item in (args.views or "").split(",") if item.strip())
    png = render_views(
        stl,
        views=views or DEFAULT_VIEWS,
        width=args.width,
        height=args.height,
        caption=f"{manifest.get('name') or args.asset_id} {target}",
    )
    out = (
        Path(args.out).expanduser()
        if args.out
        else ws.root / "cache" / (f"previews/{args.asset_id}_{target}.png")
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png)
    _print_json(_asset_payload(args, target, image_path=str(out), bytes=len(png)))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from .report import build_report
    from .runtime import Runtime

    ws, _, _ = _load(args)
    rt = Runtime.create(workspace=ws, config_path=args.config)
    _print_json(build_report(rt, args.asset_id, args.revision or ""))
    return 0


def cmd_view(args: argparse.Namespace) -> int:
    import webbrowser

    from .viewer import (
        VIEWER_FILE,
        collection_html,
        entry_from_stl,
        write_legacy_redirect,
    )

    ws, assets, manifest, target, _ = _built_revision(args)
    name = str(manifest.get("name") or args.asset_id)
    entries = []
    for item in manifest.get("revisions", []):
        revision = str(item.get("revision") or "")
        model = assets.revision_dir(args.asset_id, revision) / "model.stl"
        if not model.is_file():
            continue
        checks = (item.get("build") or {}).get("checks") or {}
        entries.append(
            entry_from_stl(
                model,
                revision=revision,
                created_at=str(item.get("created_at") or ""),
                volume_mm3=checks.get("volume_mm3"),
            )
        )
    if not entries:
        raise Print3DError(
            f"Asset {args.asset_id} has no built revisions",
            hint="Call model_build (or `print3d cad run`) first.",
        )
    path = (
        Path(args.out).expanduser() if args.out else assets.asset_dir(args.asset_id) / VIEWER_FILE
    )
    if path.parent.resolve() == assets.asset_dir(args.asset_id).resolve():
        for entry in entries:
            entry["stl"] = f"{entry['revision']}/model.stl"
    html = collection_html(
        entries,
        title=name,
        subtitle=f"{len(entries)} revisions · interactive 3D",
        name=name,
        selected=target,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8", newline="\n")
    path.chmod(0o644)
    for entry in entries:
        legacy_dir = assets.revision_dir(args.asset_id, entry["revision"])
        if (legacy_dir / VIEWER_FILE).is_file():
            write_legacy_redirect(legacy_dir, title=name)
    result = {
        "path": path,
        "bytes": len(html.encode("utf-8")),
        "triangles": sum(entry["triangles"] for entry in entries),
        "revisions": len(entries),
    }
    path = path.resolve()
    if args.open:
        webbrowser.open(path.as_uri())
    _print_json(
        _asset_payload(
            args,
            target,
            viewer_path=str(path),
            bytes=result["bytes"],
            triangles=result["triangles"],
            revisions=result["revisions"],
            opened=bool(args.open),
        )
    )
    return 0


def cmd_asset(args: argparse.Namespace) -> int:
    from .web.server import DEFAULT_PORT, serve

    ws = _workspace(args)
    port = args.port if args.port is not None else DEFAULT_PORT
    dashboard = serve(ws, port=port)
    _print_json(
        {
            "ok": True,
            "url": f"http://127.0.0.1:{dashboard.port}",
            "readonly": False,
            "writes": ["export", "slice", "print", "printer"],
            "workspace": str(ws.root),
        }
    )
    try:
        dashboard.wait()  # blocks until Ctrl-C; main() maps that to exit 130
    finally:
        dashboard.shutdown()
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    _print_json({"ok": True, "name": "print3d", "version": __version__})
    return 0


# --------------------------------------------------------------------------- #


def _command(
    group: Any,
    name: str,
    help_text: str,
    func: Callable[[argparse.Namespace], int] | None = None,
    parents: list[argparse.ArgumentParser] | None = None,
) -> argparse.ArgumentParser:
    """Add one subcommand parser and optionally bind its handler function."""
    parser = group.add_parser(name, parents=parents or [], help=help_text)
    if func is not None:
        parser.set_defaults(func=func)
    return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="print3d",
        description="Self-hosted MCP bridge for 3D-printing tools.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--workspace", default=os.environ.get("PRINT3D_WORKSPACE", DEFAULT_WORKSPACE)
    )
    common.add_argument("--config", default=None, help="explicit config.json path")

    sub = parser.add_subparsers(dest="command", required=True)

    p = _command(sub, "init", "create workspace and default config", cmd_init, [common])
    p.add_argument("--force", action="store_true")

    p = _command(sub, "capabilities", "print capability report (JSON)", cmd_capabilities, [common])

    p = _command(sub, "status", "print system status (JSON)", cmd_status, [common])

    p = _command(
        sub,
        "doctor",
        "check Python, workspace, CAD, other engines, Blender, slicer and printers",
        cmd_doctor,
        [common],
    )

    p = _command(
        sub,
        "engines",
        "list modelling engines, or install/upgrade one (JSON)",
        cmd_engines,
        [common],
    )
    p.add_argument(
        "engines_action",
        nargs="?",
        choices=("list", "install"),
        default="list",
        help="list engine status (default) or install/upgrade an engine",
    )
    p.add_argument("name", nargs="?", help="engine name for `install`")

    p = _command(
        sub,
        "install-mcp",
        "show or write this server into common agent client configs",
        cmd_install_mcp,
        [common],
    )
    p.add_argument(
        "--client",
        action="append",
        choices=["claude-desktop", "cursor", "gemini", "windsurf", "claude-code", "codex"],
    )
    p.add_argument("--path", default=None, help="explicit config file (single client)")
    p.add_argument("--write", action="store_true", help="apply the change (default: dry run)")
    p.add_argument("--remove", action="store_true", help="remove the print3d entry")
    p.add_argument("--force", action="store_true", help="replace a different existing entry")

    p = _command(sub, "bundle", "build a .mcpb archive", cmd_bundle, [common])
    p.add_argument("-o", "--out", default=None)

    p = _command(sub, "recipe", "list, show or render built-in recipes", None, [common])
    rsub = p.add_subparsers(dest="recipe_command", required=True)
    rp = _command(rsub, "list", "list recipes", cmd_recipe)
    rp = _command(rsub, "show", "show one recipe", cmd_recipe)
    rp.add_argument("name")
    rp = _command(
        rsub,
        "render",
        "render a recipe to a script (cad or blender) plus a spec",
        cmd_recipe,
    )
    rp.add_argument("name")
    rp.add_argument("--params", default=None, help="JSON object of overrides")

    p = _command(sub, "skill", "show or install the bundled agent skill", None, [common])
    ssub = p.add_subparsers(dest="skill_command", required=True)
    sp = _command(ssub, "list", "list bundled skills", cmd_skill)
    sp = _command(ssub, "show", "print a skill", cmd_skill)
    sp.add_argument("name")
    sp = _command(ssub, "install", "copy a skill into an agent skills directory", cmd_skill)
    sp.add_argument("name")
    sp.add_argument("--dest", default=None)
    sp.add_argument("--force", action="store_true")

    p = _command(sub, "config", "print resolved config (keys redacted)", cmd_config, [common])

    p = _command(sub, "tools", "print registered MCP tools (JSON)", cmd_tools, [common])
    p.add_argument(
        "--check",
        action="store_true",
        help=(
            "verify the registry, the hint tables, the bundled skills and the recipe "
            "docs agree; exits non-zero when they drift"
        ),
    )
    p.add_argument("--tier", default=None, help="core / standard / all (default: config)")

    p = _command(sub, "serve", "run the MCP server", cmd_serve, [common])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--stdio", action="store_true", help="stdio transport (default)")
    mode.add_argument("--http", action="store_true", help="streamable HTTP transport")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--tier", default=None, help="core / standard / all (default: config)")

    p = _command(sub, "job", "inspect jobs", None, [common])
    jsub = p.add_subparsers(dest="job_command", required=True)
    jp = _command(jsub, "list", "list recent jobs", cmd_job)
    jp.add_argument("--limit", type=int, default=20)
    jp = _command(jsub, "show", "show one job", cmd_job)
    jp.add_argument("job_id")

    p = _command(sub, "cad", "run CAD scripts locally", None, [common])
    csub = p.add_subparsers(dest="cad_command", required=True)
    cp = _command(csub, "run", "execute a build123d model.py in the sandbox", cmd_cad)
    cp.add_argument("script", help="path to model.py")
    cp.add_argument("--workdir", default=None, help="output directory (default: script's dir)")
    cp.add_argument("--timeout", type=float, default=None, help="wall-clock seconds")
    cp.add_argument("--python", default=None, help="CAD interpreter (default: config.cad.python)")

    p = _command(sub, "image", "generate a concept image (text -> image)", cmd_image, [common])
    p.add_argument("prompt", help="what the image should show")
    p.add_argument("--name", required=True, help="asset-style name, e.g. cable-clip")
    p.add_argument("--provider", default=None, help="image provider id (default: first enabled)")
    p.add_argument("--size", default=None, help="e.g. 1024x1024")
    p.add_argument("--out", default=None, help="copy the PNG to this path")

    p = _command(sub, "report", "write report.html for a built revision", cmd_report, [common])
    p.add_argument("asset_id")
    p.add_argument("--revision", default="")

    p = _command(sub, "preview", "render a built model to PNG", cmd_preview, [common])
    p.add_argument("asset_id")
    p.add_argument("--revision", default="")
    p.add_argument("--views", default="", help="comma list: iso,front,top,right")
    p.add_argument("--width", type=int, default=900)
    p.add_argument("--height", type=int, default=700)
    p.add_argument("--out", default=None, help="output PNG (default: cache/previews/)")

    p = _command(sub, "view", "write an interactive 3D HTML viewer", cmd_view, [common])
    p.add_argument("asset_id")
    p.add_argument("--revision", default="")
    p.add_argument("--out", default=None, help="output HTML (default: next to model.stl)")
    p.add_argument("--open", action="store_true", help="open the viewer in the default browser")

    p = _command(sub, "asset", "asset catalog dashboard", None, [common])
    asub = p.add_subparsers(dest="asset_command", required=True)
    asp = _command(asub, "serve", "serve the local web dashboard (binds 127.0.0.1 only)", cmd_asset)
    asp.add_argument("--port", type=int, default=None, help="port to bind (default: 8765)")

    p = _command(sub, "version", "print version", cmd_version, [common])

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Print3DError as exc:
        _print_json({"ok": False, "error": error_payload(exc)})
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
