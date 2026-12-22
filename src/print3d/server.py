"""MCP server wiring: transports, auth, and the M0 tool surface.

The server is intentionally thin.  Tool implementations live in
:mod:`print3d.tools` and receive a :class:`Runtime`, so they can be unit tested
without speaking MCP.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import sys
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from . import __version__
from .config import (
    LoadedConfig,
    Secrets,
)
from .errors import (
    ConfigError,
)
from .instructions import instructions_for
from .resources import register_prompts, register_resources
from .runtime import Runtime, job_payload, tool_error
from .tiers import normalise_tier
from .tools import register_all

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _strip_schema_titles(schema: Any) -> Any:
    """Drop JSON-Schema ``title`` keys, which pydantic adds and no client needs.

    They are pure context cost: every request carries the whole tool schema, and
    a ``title`` is just a title-cased copy of the parameter name.
    """

    if isinstance(schema, dict):
        return {key: _strip_schema_titles(value) for key, value in schema.items() if key != "title"}
    if isinstance(schema, list):
        return [_strip_schema_titles(item) for item in schema]
    return schema


def _strip_schema_defaults(schema: Any) -> Any:
    """Drop JSON-Schema ``default`` annotations from the tool listing.

    The handler signature still applies the identical default and every
    optional property is already absent from ``required``; the annotation only
    restates it.  Descriptions keep the defaults that matter for a call.
    """

    if isinstance(schema, dict):
        return {key: _strip_schema_defaults(value) for key, value in schema.items() if key != "default"}
    if isinstance(schema, list):
        return [_strip_schema_defaults(item) for item in schema]
    return schema


def _strip_schema_noise(schema: Any) -> Any:
    """Simplify two JSON-Schema spellings that carry no extra information.

    ``additionalProperties: true`` is the JSON-Schema default, and an optional
    parameter's ``anyOf: [X, {"type": "null"}]`` wrapper only restates that it
    may be omitted (optionality itself lives in ``required``).  Collapsing both
    keeps every accepted non-null shape and the whole ``required`` list intact.
    """

    if isinstance(schema, dict):
        out = {}
        for key, value in schema.items():
            if key == "additionalProperties" and value is True:
                continue
            out[key] = _strip_schema_noise(value)
        any_of = out.get("anyOf")
        if isinstance(any_of, list) and len(any_of) == 2:
            nulls = [index for index, item in enumerate(any_of) if item == {"type": "null"}]
            if len(nulls) == 1:
                return any_of[1 - nulls[0]]
        return out
    if isinstance(schema, list):
        return [_strip_schema_noise(item) for item in schema]
    return schema


def _compact_json_text(text: str) -> str | None:
    """Return ``text`` re-serialised as compact JSON, or ``None`` if it is not JSON.

    Tools return dicts; FastMCP renders them as pretty-printed JSON text blocks
    and mirrors them in ``structuredContent``.  Print3DFastMCP drops that
    duplicate and, by default, compacts the surviving text.  The parsed value is
    identical either way; the whitespace is pure context cost for a model
    reading the text block.
    """

    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _compact_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    compacted = []
    for block in content:
        if isinstance(block, TextContent):
            text = _compact_json_text(block.text)
            if text is not None:
                block = block.model_copy(update={"text": text})
        compacted.append(block)
    return compacted


def _compact_result(result: Any) -> Any:
    """Shrink JSON text blocks in a FastMCP tool result."""
    if isinstance(result, CallToolResult):
        return result.model_copy(update={"content": _compact_content(result.content)})
    if isinstance(result, tuple) and len(result) == 2:
        return _compact_content(result[0])
    return _compact_content(result)


def _strip_structured(result: Any) -> Any:
    """Drop the structured copy of a payload; the JSON text block is the payload."""
    if isinstance(result, CallToolResult):
        return result.model_copy(update={"structuredContent": None})
    if isinstance(result, tuple) and len(result) == 2:
        return result[0]
    return result


class Print3DFastMCP(FastMCP):
    """FastMCP with token-lean tool schemas and optional compact JSON payloads."""

    #: ``compact`` (default) re-serialises the same JSON without indentation;
    #: ``full`` keeps the historical pretty-printed JSON text.
    payload_mode: str = "compact"

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        result = await super().call_tool(name, arguments)
        # Every tool has the same JSON in its text block.  Returning that payload
        # again in structuredContent doubles the wire cost with no new information.
        result = _strip_structured(result)
        if self.payload_mode == "compact":
            return _compact_result(result)
        return result

    async def list_tools(self) -> list[Any]:
        tools = await super().list_tools()
        # Pure-metadata savings with no behavioural meaning: FastMCP derives a
        # generic ``{toolName}DictOutput`` output schema for every tool although
        # every tool returns dict[str, Any], per-property "title" strings just
        # restate the parameter name, and "default" annotations repeat the Python
        # signature (optionality is still carried by "required").  Dropping all
        # three keeps name/type/enum/required intact and cuts the listing further.
        return [
            tool.model_copy(
                update={
                    "inputSchema": _strip_schema_noise(_strip_schema_defaults(_strip_schema_titles(tool.inputSchema))),
                    "outputSchema": None,
                }
            )
            for tool in tools
        ]


def build_server(
    runtime: Runtime | None = None,
    *,
    name: str = "print3d",
    tier: str | None = None,
    prefetch_cad: bool = True,
) -> FastMCP:
    """Create the FastMCP application with the requested tool tier registered.

    ``prefetch_cad`` is on for the long-lived server (``print3d serve``): importing
    build123d costs ~2 s and paying it in a background thread keeps the first
    ``model_build`` and ``model_measure`` warm.  Short-lived CLI commands that
    only need the tool surface pass ``False`` so they neither spawn a zygote nor
    wait for one.
    """

    rt = runtime or Runtime.create(recover_jobs=True)
    if prefetch_cad:
        with contextlib.suppress(Exception):
            from .cad import prefetch as _prefetch_cad

            _prefetch_cad(rt.loaded.config.cad.python)
        with contextlib.suppress(Exception):
            from .features import prefetch as _prefetch_features

            _prefetch_features(rt.loaded.config.cad.python)
    host = rt.loaded.config.server.host
    port = rt.loaded.config.server.port
    resolved_tier = normalise_tier(tier or rt.loaded.config.server.tool_tier)
    # ``route`` reports an alternative as runnable only if its registrar actually
    # ran at this tier, so the runtime has to know which tier is live.
    rt.tier = resolved_tier

    server = Print3DFastMCP(
        name=name,
        instructions=instructions_for(resolved_tier),
        host=host,
        port=port,
    )
    # FastMCP otherwise advertises the ``mcp`` package version; hosts show this
    # string in their server list, so report Print3D's own version instead.
    if hasattr(server, "_mcp_server"):
        server._mcp_server.version = __version__

    # JSON text blocks are rendered on every tool response.  ``compact`` drops
    # the indentation without changing the parsed payload.
    server.payload_mode = rt.loaded.config.server.payload_mode

    register_all(server, rt, tier=resolved_tier)
    register_resources(server, rt)
    register_prompts(server, rt)
    return server


def _bearer_token(loaded: LoadedConfig, secrets: Secrets) -> str | None:
    env_name = loaded.config.server.token_env or "PRINT3D_TOKEN"
    token = os.environ.get(env_name, "").strip()
    if token:
        return token
    token = str(secrets.section("server").get("token") or "").strip()
    return token or None


class BearerAuth:
    """Minimal ASGI middleware: require ``Authorization: Bearer <token>``."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        supplied = headers.get("authorization", "")
        expected = f"Bearer {self.token}"
        # Constant-time compare: a lenient != leaks the token one byte at a time.
        if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            body = json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "unauthorized",
                        "message": "missing or invalid bearer token",
                        "hint": "Send Authorization: Bearer <token> using the value from PRINT3D_TOKEN or secrets.json server.token.",
                        "details": {},
                    },
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b'Bearer realm="print3d"'),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def serve(
    runtime: Runtime,
    *,
    transport: str = "stdio",
    host: str | None = None,
    port: int | None = None,
    tier: str | None = None,
) -> None:
    """Run the server over stdio or streamable HTTP.

    Non-loopback HTTP binds require a bearer token, otherwise we refuse to start:
    an unauthenticated CAD/printer bridge on the LAN is exactly the failure mode
    the design's security section calls out.
    """

    from .engine_setup import startup_notice

    notice = startup_notice(runtime.loaded, runtime.registry)
    if notice:
        print(notice, file=sys.stderr)

    server = build_server(runtime, tier=tier)
    if transport == "stdio":
        server.run("stdio")
        return

    if transport not in {"http", "streamable-http"}:
        raise ConfigError(
            f"unknown transport {transport!r}",
            hint="Use `print3d serve --stdio` or `print3d serve --http`.",
        )

    cfg = runtime.loaded.config.server
    bind_host = host or cfg.host
    bind_port = port or cfg.port
    token = _bearer_token(runtime.loaded, runtime.secrets)

    if bind_host not in LOOPBACK_HOSTS and not token:
        raise ConfigError(
            f"refusing to bind {bind_host} without a bearer token",
            hint=(
                "Set PRINT3D_TOKEN (or server.token in secrets.json) before exposing "
                "Print3D beyond loopback."
            ),
        )

    app = server.streamable_http_app()
    if token:
        app.add_middleware(BearerAuth, token=token)

    import uvicorn

    uvicorn.run(app, host=bind_host, port=bind_port, log_level="warning")


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - convenience
    from .cli import main as cli_main

    return cli_main(argv if argv is not None else sys.argv[1:])


__all__ = [
    "Runtime",
    "build_server",
    "register_prompts",
    "register_resources",
    "serve",
    "tool_error",
    "job_payload",
]
