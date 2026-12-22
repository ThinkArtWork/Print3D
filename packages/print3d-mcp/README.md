# print3d-mcp

DeepSeek Harness bundle for [Print3D](https://github.com/ThinkArtWork/Print3D), and also an npx launcher.

One package, two ways to use it:

| Usage | What it does |
| --- | --- |
| **DSH plugin** | `dsh.bundle.patch` in `package.json` points at `cordis.patch.yml`; installing it adds one `@deepseek-ai/dsh-mcp-client` row (`print3d`) to the current profile, and the tools appear as `mcp__print3d__*` |
| **npx launcher** | `npx -y print3d-mcp` starts the same stdio MCP server for any MCP client |

Neither way vendors Python: the first run downloads `print3d==0.9.0` from PyPI with `uvx`, and the DSH row uses the same version.

## Install as a DSH plugin

From the DSH plugin manager, install `print3d-mcp`. From the CLI, either of these works:

```bash
dsh plugin add print3d-mcp
dsh plugin add github:ThinkArtWork/Print3D#path:/packages/print3d-mcp
```

The bundle only declares the connection:

```text
uvx --python 3.11 --from print3d==0.9.0 print3d serve --stdio
```

Requirements:

- DSH `0.3.0-rc.3` or newer (lower bound only, no upper bound)
- `uvx` on the DSH process `PATH` (usually `~/.local/bin/uvx`)
- Network access on first start to download Print3D and its dependencies

If DSH cannot find `uvx`, install Print3D persistently and point the row's `command` at the absolute path:

```bash
uv tool install 'print3d==0.9.0'
```

## Use as an npx launcher

```bash
npx -y print3d-mcp
```

With no arguments it starts the stdio server. Resolution order:

1. `PRINT3D_PYTHON` (absolute path to a `print3d` executable)
2. `print3d` on `PATH` (version not pinned)
3. `uvx --from print3d==0.9.0 print3d` (default)

`PRINT3D_SPEC` overrides the default PyPI spec, for example `PRINT3D_SPEC='print3d==0.9.0'`.

## What it adds

- DSH: one `print3d` MCP client row, tools named `mcp__print3d__*`
- npx: one stdio MCP process, behaving like the DSH row above

Print3D keeps its own state under `~/.print3d`; the DSH session workspace is only passed as the process working directory. Cloud generation sends prompts and reference images to the configured provider; read the main project manual before enabling printer control.

## Uninstall

Remove `print3d-mcp` from the DSH plugin manager. If you used `uvx` / `uv tool`, optionally:

```bash
uv tool uninstall print3d
```

## License

MIT © 2026 ThinkArtWork
