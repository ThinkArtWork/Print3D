# Print3D Manual

[中文](MANUAL.md) · [English](MANUAL.en.md)

> **Current version 1.1.0 (released 2027-01-03).** The previous release is 1.0.1 (2026-12-30); the install commands below are written for 1.1.0. The core package no longer forces a CAD dependency.

> This is an operator's manual for users: from installation and MCP host wiring, through modelling, preview, slicing and sending a print, to where to look first when something goes wrong.
>
> - To get the project overview first: see "1.1.0 Asset Hub P2: reference images, slices and print records (released)", "1.0.1 Dashboard thumbnail fix", "1.0.0 Asset Hub and stability hardening" and "Features" in the [README](../README.en.md).
> - If you just want it running: use the agent install prompt in §1.2, or install manually per §1.3.
> - Need every slicing parameter and printer field: see §8 and §9; troubleshooting is in §13.
> - Looking for a model you made earlier, or want a dashboard: see §10, the Asset Hub.
> - 1.1.0 (released 2027-01-03): Asset Hub P2 — reference images, slices and print records join the same SQLite index and local dashboard, with type/status filtering, cross-record relation navigation, reference-image previews and Chinese/English switching; the model drawer can export STL / STEP / 3MF or start a custom-parameter slice that lands in the Slices module; the dashboard manages printers and sends/reprints, with Bambu LAN handed off through Bambu Connect as a full sliced-project `gcode.3mf` (verified end to end on a Bambu Lab A1); the bed temperature defaults to 65 °C, Bambu Studio `include` templates are materialized so dynamic flow calibration and bed leveling run, `/api/slice/options` is stale-while-revalidate, and the FreeCAD worker stops writing `.pyc` into the signed `.app`. The MCP tool surface, parameters and confirmation strings are unchanged (core 14 / standard 31 / all 41); the index schema moves to v3 and migrates automatically. See "1.1.0 Asset Hub P2: reference images, slices and print records (released)" in the [README](../README.en.md).
> - 1.0.1 (released 2026-12-30): fixes Asset Hub dashboard thumbnails that never loaded because of the `hidden` + `loading="lazy"` conflict; assets with a preview now show it directly and fade it in once loaded, and keep the glyph fallback otherwise. The README showcase now includes the Asset Hub dashboard and the main battle tank split-exploded view. No tool-surface, schema or data-format changes; the Bambu Connect handoff is not part of this release. See "1.0.1 Dashboard thumbnail fix (released)" in the [README](../README.en.md).
> - 1.0.0 (released 2026-12-30): adds the Asset Hub (7 `asset_*` tools, SQLite FTS5 Chinese/English search, statuses and controlled tags, a provenance timeline and a read-only web dashboard); the tier distribution becomes 14 / 31 / 41. Fixes migration concurrency, search, web security and tool annotations, and corrects documentation counts. See "1.0.0 Asset Hub and stability hardening (released)" in the [README](../README.en.md).
> - 0.9.1 (released 2026-12-22; engine loop, on-demand context and 3MF mesh editing): `route.next.arguments` now carries the recommended engine and `model_write` uses that engine for a new asset when installed; `core` grows to 14 tools; instructions are generated per tier and trimmed; four 3MF tools (`mesh_inspect`, `mesh_compare`, `mesh_hole_resize`, `mesh_repair`) are added in `all`, with a new `networkx` dependency. See "Engine loop, on-demand context and 3MF mesh editing in 0.9.1 (released)" in the [README](../README.en.md).
> - 0.9.0 (released 2026-12-22; security, engine and integrity review fixes): fixes 20 security, engine and data-integrity issues; the tool count and confirmation strings are unchanged; compact JSON is now the default and the duplicate `structuredContent` is gone. See “Security, engine and integrity review fixes in 0.9.0 (released)” in the [README](../README.en.md).
> - Version 0.5.2 (released; Windows regression passed) merges printers field-by-field inside the lock, recognises Windows lock contention, clears artifact mappings on a failed rebuild (since the 2026-12-22 revision, a failed rebuild of an already built revision keeps its last good artifacts), leases a job before writing `job.json`, and recovers stale jobs only when the server starts.
> - Version 0.5.0 (released) adds a cross-process `config.json` lock, re-checks meshes sliced with `allow_open` before `send`, creates the bridge token directory `0700`, removes the 19 pre-0.4.0 tool names from the MCP surface, and moves G-code parsing to `print3d/gcode.py`.
> - Version 0.4.3 (passed Windows regression) fixes failed builds shadowing the last good revision, jobs sent to printers in unknown states, cross-origin redirect leaks, silently ignored negative slice options, and `printer_save` dropping fields; it also feeds OCC `is_valid` into the evidence verdict. See “Fixes in 0.4.3” in the [README](../README.en.md).
> - Version 0.4.2 (released 2026-12-07) adds MCP resources / prompts, tool tiers, client setup, recipes/skill, PrusaSlicer / Bambu Studio adapters, plus `model_fit` and `model_report`; the 0.3.0 spec v2 features, `model_measure` / `model_diff`, `doctor` and `send` safety remain the base. See §18, §6.2 and "What's new in 0.4.2" in the [README](../README.en.md).
>
> Commands below are written as `print3d`:
>
> - installed with `uv tool install "print3d==1.1.0"`: run it directly;
> - one-off runs: use `uvx --python 3.11 --from "print3d==1.1.0" print3d ...`;
> - source development: from the repository root, replace `print3d` with `uv run print3d`.
>
> Only a source install needs the repository root; a PyPI install works from any directory.

## Table of contents

1. [Installation and initialisation](#1-installation-and-initialisation)
2. [Connecting an MCP host](#2-connecting-an-mcp-host)
3. [Your first part](#3-your-first-part)
4. [Assets, revisions and jobs](#4-assets-revisions-and-jobs)
5. [Choosing a modelling path](#5-choosing-a-modelling-path)
6. [Preview, drawings and export](#6-preview-drawings-and-export)
7. [Printability check and orientation](#7-printability-check-and-orientation)
8. [Slicing](#8-slicing)
9. [Printers and sending a print](#9-printers-and-sending-a-print)
10. [Asset Hub](#10-asset-hub)
11. [Configuration and secrets](#11-configuration-and-secrets)
12. [Security boundaries](#12-security-boundaries)
13. [Troubleshooting](#13-troubleshooting)
14. [CLI quick reference](#14-cli-quick-reference)
15. [Common recipes](#15-common-recipes)
16. [Upgrade, backup and uninstall](#16-upgrade-backup-and-uninstall)
17. [More documentation](#17-more-documentation)
18. [Agent integration](#18-agent-integration)

---

## 1. Installation and initialisation

### 1.1 What you need

| Item | Requirement | Notes |
| --- | --- | --- |
| Python | 3.11+ | 3.11 / 3.12 / 3.13 all work |
| System | macOS / Linux / Windows 10–11 x64 | Subprocess isolation on Windows is a Job Object plus a wall-clock timeout, without POSIX `rlimit`; see §12 |
| [uv](https://docs.astral.sh/uv/) | Recommended | Your own venv + `pip` works too |
| Disk | About 70 MB installed for the core; about 250 MB with build123d/OCP | Disk-usage estimate, not a network download size; modelling engines are installed on demand (`print3d engines install build123d`) |
| Blender (optional) | 4.2+ | Required by `blender_scene`, `mesh_fit`, `model_preview(quality="render")` |
| OrcaSlicer (optional) | 2.x | Required by `slice_*`; uses the CLI you already installed |

**No API key is required** for parametric modelling, preview, printability checks and export. Keys only affect optional paths such as concept images and cloud generation.

### 1.2 Let an agent install it (recommended for newcomers)

You do not have to type every command yourself. Copy the block below (GitHub has a copy button in the top-right corner of a code block) and hand it to an agent that can run commands:

```text
You are my installation assistant. Install the Print3D MCP server on this macOS / Linux / Windows machine:

Repository: https://github.com/ThinkArtWork/Print3D
Requirements: Python 3.11+, uv; git only for a source install.

1. Check the system and dependencies; if uv is missing, install it the official way; if Python is too old, tell me — do not change the system Python on your own.
2. Run: uvx --python 3.11 --from "print3d==1.1.0" print3d init. Do not add [cad]; the core package carries no CAD dependency.
3. Run print3d doctor and print3d capabilities (or uv run for a source install) and report the modelling engines, rendering, slicer and printer status.
4. Check whether OrcaSlicer and Blender are installed; if missing, only report it — do not download large files automatically.
5. Generate a stdio config for my Agent (DSH / Claude Desktop / Codex / WorkBuddy / Trae), preferring uvx. If the GUI cannot find uvx, use the absolute path from command -v uvx. Show me the config before writing.
6. Do not install a modelling engine yet. When I ask for parametric modelling, run: uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d.
7. Do not ask for API keys; core features do not need one. Finally, give me a test prompt.
```

### 1.3 Installing from PyPI (recommended)

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/). No repository clone is required.

One-off runs, without installing globally:

```bash
uvx --python 3.11 --from "print3d==1.1.0" print3d init
uvx --python 3.11 --from "print3d==1.1.0" print3d capabilities
```

The core package no longer forces a CAD dependency: the first run downloads only Python 3.11 (if missing) and the core dependencies. Parametric modelling and STEP feature measurement need a modelling engine; install it when you need it:

```bash
uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d
```

That installs build123d/OCP (about 250 MB) into the same uvx environment; `print3d engines` shows every engine's status, FreeCAD must be installed separately, and Sculta uses `print3d engines install sculta`. To get CAD in one step, replace `print3d==1.1.0` with `print3d[cad]==1.1.0`. Note that the `uvx` environment is temporary: when its cache is cleared or the spec changes, engines installed into it are not kept. For regular use, install it persistently instead:

```bash
uv tool install "print3d==1.1.0"
print3d init
print3d capabilities
print3d engines install build123d   # when you need parametric modelling
```

`uv tool install` puts `print3d` in `~/.local/bin`. An Agent launched from a GUI may not have that directory on `PATH`; in that case use the absolute path from `command -v print3d` (`print3d.exe` on Windows).

#### Install from source (development)

```bash
git clone https://github.com/ThinkArtWork/Print3D.git
cd Print3D
uv sync --extra dev --extra cad
uv run print3d init
```

Windows uses the same commands; only the entry point moves to `.venv\Scripts\` (PowerShell):

```powershell
git clone https://github.com/ThinkArtWork/Print3D.git
cd Print3D
uv sync --extra dev --extra cad
.\.venv\Scripts\print3d.exe init
```

`uv sync --extra dev --extra cad` creates `.venv` and installs both the dev dependencies and the parametric-modelling stack (build123d/OCP, about 250 MB). Drop `--extra cad` for slicing/printing only and run `uv run print3d engines install build123d` when you need modelling.

```bash
uv run ruff check src
```

> On Windows, an OrcaSlicer `--help` that prints nothing does not break slicing: Print3D only trusts the help text when there is some, and otherwise treats the CLI flags as unverified and carries on.<br>
> Windows needs 64-bit Python; `cadquery-ocp-novtk` has no win_arm64 wheel, so Windows on ARM is not supported yet.

A source install is for development only. Regular users should use `uvx` or `uv tool install` above.

### 1.4 Initialising the workspace

```bash
print3d init
print3d capabilities
```

The default workspace is `~/.print3d`. `init` creates the directory skeleton and `config.json`, **writes no secrets**, and does not overwrite existing configuration; add `--force` when you really want it rewritten.

```bash
# Multiple instances / tests: use another workspace
print3d init --workspace /path/to/print3d-workspace

# Or use an environment variable
export PRINT3D_WORKSPACE=/path/to/print3d-workspace
```

The workspace then contains:

```text
<workspace>/
  assets/         # one directory per asset; revisions live in v001/, v002/…
  cache/          # rebuildable cache such as preview images
  config.json     # non-sensitive configuration
  exports/        # default destination for asset(action="export") (created on first export)
  jobs/           # background job records, job.json
  logs/
  profiles/       # slicing profiles (e.g. your U1 preset)
  references/     # generated concept images
  secrets.json    # optional; readable by you alone (see §11.3)
  slices/         # slicing output: plate_1.gcode, statistics.json
```

`print3d config` prints the merged effective configuration; for secrets it only ever shows "present or not", never the value. Precedence is:

```text
CLI flags > environment variables > <workspace>/config.json > built-in defaults
```

---

## 2. Connecting an MCP host

Print3D is a standard MCP server and has no UI of its own. A host (DSH, Claude Desktop, Codex, Cursor, …) launches it, and then the host's model calls the tools.

### 2.1 stdio (most common)

Add an entry to the host's MCP configuration:

```json
{
  "mcpServers": {
    "print3d": {
      "command": "uvx",
      "args": ["--python", "3.11", "--from", "print3d==1.1.0", "print3d", "serve", "--stdio"],
      "env": {
        "PRINT3D_WORKSPACE": "/absolute/path/to/.print3d"
      }
    }
  }
}
```

Three things people trip over:

- **The host must be able to find `command`**: either on `PATH` or as an absolute path. The host will not `cd` for you and will not expand `~`. On macOS `uvx` usually lives in `~/.local/bin`, which a GUI-launched host may not have on `PATH`; use the output of `command -v uvx` in that case. On Windows use the absolute path to `uvx.exe` and write backslashes as `\\` in JSON.
- **The first start downloads Python and the core dependencies** (no longer the build123d/OCP CAD stack); how long that takes depends on your network and package mirror and may exceed the host's default timeout. When you need modelling, run `uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d` with the same `--from` spec so the engine lands in the uvx environment the host uses — that environment is temporary and the engine must be reinstalled if its cache is cleared. You can also warm it with `uv tool install "print3d==1.1.0"`, then set `command` to `print3d` and `args` to `["serve", "--stdio"]`, and install engines into that persistent environment with `print3d engines install build123d`.
- If you want the workspace to follow the project, point `PRINT3D_WORKSPACE` at the project's `.print3d`; otherwise `~/.print3d` is used (`%USERPROFILE%\.print3d` on Windows).

### 2.2 DSH

The first release provides a DSH bundle named `print3d-mcp` (source in the repository's `packages/print3d-mcp/`). Installing it from DSH's Plugins / extensions page registers a stdio MCP server called `print3d`. The bundle only writes MCP configuration; it does not install Python, so `uvx` must already exist on the machine.

You can also install it from the command line:

```bash
dsh plugin add print3d-mcp
# or install straight from the repository subdirectory
dsh plugin add github:ThinkArtWork/Print3D#path:/packages/print3d-mcp
```

Before installing, confirm that the DSH GUI can find `uvx`; if it cannot, change `command` in the bundle configuration to an absolute path. If the old `@local/print3d-mcp` (source pointing at the repository's `dsh-print3d-mcp/`) shows `missing`, remove it before installing the new package; do not keep both entries.

Without the bundle, add a stdio server under DSH's `Settings → MCP` using the configuration in §2.1. If your DSH version has no MCP settings page, fall back to editing the profile's `cordis.patch.yml`, using `mcp-manager` as the entry `id`, then restart DSH. This is a manual fallback; the installer should not edit the profile directly.

### 2.3 streamable HTTP

```bash
# listen on loopback only
print3d serve --http

# access from another machine: set a token first
export PRINT3D_TOKEN="$(openssl rand -hex 32)"
print3d serve --http --host 0.0.0.0 --port 8765
```

The default address is `http://127.0.0.1:8765/mcp`. Rules:

- When binding a non-loopback address, **the server refuses to start without a token**;
- Clients use `Authorization: Bearer <token>`;
- Do not expose the port to the public internet. For cross-machine access, put it behind Tailscale / an SSH tunnel / a reverse proxy.

### 2.4 Verifying the connection

Once connected, have the host call these two read-only tools:

```text
capabilities()      # are CAD / render / slicing / provider / printer ready
system_status()     # version, workspace, job counts; writes_performed: false
```

In `capabilities`, look mainly at:

- `cad.available: true`: build123d is available;
- `engines[]`: registered modelling engines — `name`, `available`, `default`, `parametric`, `outputs`; `name` is the value for `model_write(..., engine=...)`. `build123d` is the default;
- `providers.cloud[].ready`: whether cloud generation has a key configured; `views` lists the multi-view angles that provider accepts (empty means no multi-view);
- `targets`: whether slicing targets resolve to presets;
- `printers`: whether printers are configured.

---

## 3. Your first part

Give the host a sentence that is specific enough, for example:

> Make a 120 × 80 × 22 mm three-compartment tray, 2.4 mm walls, 3 mm floor, R8 corners, and output STL and STEP.

The host will usually follow this chain:

```text
capabilities() → model_write(script, confirm="WRITE <name>")
→ model_build(asset_id, confirm="BUILD <asset_id>")
→ model_preview(asset_id) → printability_check(asset_id, target="u1")
→ slice(action="plan", asset_id, "u1") → slice(action="run", ..., confirm="SLICE <asset_id> u1")
→ printer(action="status", "u1") → send(..., confirm="PRINT u1 <slice_id>")
```

You do not need to remember every step, but you do need to know what each one does, especially `confirm`:

- `model_write` only saves the script (and the reference image); it does not execute geometry;
- `model_build` executes in a subprocess and returns real geometry checks;
- `model_preview` only writes the preview cache; it does not change the asset;
- `slice(action="plan")` is a dry run and writes no files;
- `send` is the only tool that actually makes the printer move; by default it uploads and starts immediately.

### 3.1 A minimal script

```python
from build123d import *

PARAMS = {"size": 40, "thickness": 10, "hole": 8}


def build_part():
    with BuildPart() as part:
        Box(PARAMS["size"], PARAMS["size"], PARAMS["thickness"],
            align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations((0, 0, PARAMS["thickness"])):
            Hole(radius=PARAMS["hole"] / 2, depth=PARAMS["thickness"])
    return part.part
```

This script gives you a 40 × 40 × 10 mm block with an 8 mm through-hole in the centre. `model_build` returns something like:

```json
{
  "ok": true,
  "checks": {
    "watertight": true,
    "bbox_mm": [40.0, 40.0, 10.0],
    "volume_cm3": 15.497,
    "solids": 1,
    "faces": 7,
    "triangles": 520,
    "degenerate_triangles": 0,
    "boundary_edges": 0,
    "nonmanifold_edges": 0
  }
}
```

How to read it (everything is under `checks`):

1. `solids == 1`: one solid, not loose pieces;
2. `watertight == true` and `boundary_edges == 0`: closed;
3. `bbox_mm` / `volume_cm3`: whether size and volume match expectations;
4. `nonmanifold_edges == 0`: no non-manifold edges.

`degenerate_triangles` counts zero-area faces (three coincident vertices). They are common at fillet and chamfer seams, do not affect printing, and take no part in the verdict above — the field only reports them. So a non-zero value is **not** a reason to change the script; `watertight: true` still means the surface is closed.

If any one of them is off, fix the script before slicing; do not gamble in the slicer.

### 3.2 Using the CLI when you have no host

To check a script quickly, you can bypass the asset store and run it directly:

```bash
print3d cad run model.py --workdir /tmp/print3d-build
```

It writes `model.stl` / `model.step` into `/tmp/print3d-build` and prints the same `checks`. Good for tuning geometry; it creates no asset and does not show up in `asset(action="list")`.

---

## 4. Assets, revisions and jobs

### 4.1 Common identifiers

| ID | Form | Source | Purpose |
| --- | --- | --- | --- |
| `asset_id` | `a_…` | `model_write` / `blender_scene` / `generate_*` / `mesh_fit` | One model asset |
| `revision` | `v001`, `v002`… | Appended by each `model_write` | A snapshot of an asset |
| `job_id` | `j_…` | Cloud generation, local generation, slicing, sending | Background job |
| `slice_id` | `s_…` | `slice(action="run")` | The output of one slicing run |

`asset(action="list")` lists assets and their latest revision; `model_show(asset_id, revision=...)` inspects a given revision (the script is omitted by default; pass `include_script=True` to read it; `history_limit=N` keeps only the newest N revisions and `include_params=False` omits the params block) and lists each revision's prompt, reference image, geometry checks, drawing and viewer under `revisions`.

### 4.2 How revisions are created

- The first `model_write(script, name="parts-tray", confirm="WRITE parts-tray")` creates the asset and `v001`;
- Pass `asset_id` and write again to get `v002`; old revisions are kept as they are;
- `model_build` only builds the given revision; it does not create a new one;
- To go back to an old revision: read the old script with `model_show(..., include_script=True)` and `model_write` it as a new revision (history preserved), or just look at the old geometry with `model_view(..., revision="v001")`.

Do not mix modelling backends within one asset: `model_write` creates a `build123d` asset by default (pass `engine=` for another modelling engine — see 5.7 — and the asset keeps that engine), `blender_scene` creates `blender` assets, and `generate_*` creates `cloud` / `local` assets. Mixing them raises a type error.

### 4.3 Async jobs

Cloud generation, local generation, slicing and sending are all background jobs:

```text
generate(action="cloud", ...) / generate(action="local", ...) / slice(action="run", ...) / send(...)
  → returns a job_id immediately
  → poll job_status(job_id), or CLI: print3d job show <job_id>
  → on success, take result (asset_id / slice_id / upload result)
```

`job_status` returns `state`, `progress`, `message`, `result` and any error. `view="summary"` omits result/params/artifacts and reports only their sizes/counts; `include_result=False` omits just the result. When a job fails, do not look at `state` alone: `error.message` and `error.hint` usually already say what to do next.

---

## 5. Choosing a modelling path

| Your input | Recommended path | Entry point | Output |
| --- | --- | --- | --- |
| An image or prompt and no decision yet | Decide the route first | `route` | Recommended path + reasons + a `record` to pass on |
| Text description with explicit dimensions | build123d parametric script | `model_write` → `model_build` | STL + STEP + viewer |
| Text description, concept image first | Concept image + build123d | `image(action="generate")` → `model_write(reference=…)` | Same, with the concept image as reference |
| Sketch / photo / existing concept image | Reference image + build123d | `image(action="import")` → `model_write(reference=…)` | Same, with a reference |
| Organic shapes, complex chamfers, arrays | Blender bpy script | `blender_scene` | STL + GLB + Cycles four-view renders + `.blend` + viewer |
| Existing mesh (STL/GLB/OBJ) that needs real dimensions | Mesh calibration | `mesh_fit` | Calibrated STL + GLB |
| Existing STEP, one feature to change | STEP input + build123d | `model_write` → `model_build(input=…)` | New revision of STL + STEP |
| A generation model already on this machine | Local command adapter | `generate(action="local")` | STL asset |
| Willing to call a cloud API | Tripo AI / Tencent Hunyuan 3D | `generate(action="cloud")` | STL asset (can be sized automatically) |

`route` is the entry point for this chapter: call it before writing any geometry. It returns the recommended path, the reasons, the alternatives this machine cannot run and what they are missing, whether to ask the user first, and which tool to call next. The test is not "how complex is this"; it is two questions — **can the shape be stated as a base solid plus named features**, and **is the acceptance a measurement or a resemblance**. Pass its `record` as `route=` to `model_write` / `blender_scene` so the revision carries the decision; `model_build` then reports a `route_check` when the geometry stops matching it (advisory, never blocking). If the request asks for a resemblance and no organic route is runnable, `route` returns `fallback: true`: it lists what `unblock` needs (a Blender install, a Tripo/Hunyuan key, a wider tier) and only builds the parametric approximation when the user accepts one. Such a revision keeps reporting `fallback_taken` on every build instead of passing the approximation off as a satisfied decision.

**Text plus a picture is still one request, but the text carries the acceptance and the picture carries the look.** With both, `route(acceptance=..., reference="image")` keeps them apart: the text says what it mounts on, how big it is and what load it takes; the picture says what it should look like. `acceptance="both"` recommends a hybrid — a parametric body for the dimensions, Blender or a generated mesh for the organic shape, and `model_assembly` across the seam. A picture with no stated acceptance makes `route` ask first: "should it look like it, or fit and work like it?" — the first goes to mesh/Blender, the second must measure the key features and stay parametric. A photo is likeness evidence by default, never a dimension source.

**A text request has two complete paths, and `route` decides which one — it does not default to build123d**: one is straight parametric modelling with `model_write` when the dimensions and structure are clear; the other is `image(action="generate")` for a concept image and then modelling from that image as the `reference`, which suits settling the shape direction first. When you already have a sketch or a photo, use `image(action="import")`. An image is not a prerequisite, but it is a legitimate optional input.

Rule of thumb: **dimensions first → build123d; shape first → Blender or a generation model; a generated model must land in millimetres via `mesh_fit` or `size_mm`.** If you are unsure, call `route` instead of guessing from "this looks complex". If two consecutive revisions of one asset fail the same check, or the spec has no dimension that can be validated, re-run `route` and change the route instead of patching the script again.

### 5.1 build123d: text → parametric model

This section uses the default modelling engine, `build123d` (`engine=` omitted); see 5.7 for engines.

The script contract (`model_build` runs static checks first):

1. The first line must be `from build123d import *`;
2. Define `def build_part()` returning **one** solid (`Part` / `Solid`);
3. Put parameters in `PARAMS`, in millimetres;
4. Put the bottom face of the part at `z=0` so it sits on the bed;
5. Only `build123d` and `math` may be imported;
6. No attribute access starting with `_`, and no dynamic entry points such as `eval` / `exec` / `open` / `getattr` / `__import__`;
7. Scripts are capped at 64 KiB.

Static analysis is defence in depth; the real isolation is the subprocess: its own process group, CPU/file/handle limits, a timeout SIGKILL and an environment allowlist. build123d, sculta, FreeCAD and third-party modelling engines declared under `cad.engines` all run with these limits. Do not treat it as a multi-tenant sandbox — it assumes the person running the script is you.

On Windows that chain becomes: the child joins a Job Object (closed, it kills the whole tree), pipes are decoded as UTF-8, and a timeout calls `TerminateJobObject`; there are **no** CPU-time, file-size or handle limits, only the wall-clock budget (all modelling-engine subprocesses follow this rule). The `sandbox` field of `print3d capabilities` reports what this machine actually enforces — do not assume parity with macOS / Linux.

**Editing an existing STEP:**

```text
asset_id = model_write(script, name="bracket-v2", confirm="WRITE bracket-v2")
model_build(asset_id, input="/path/to/bracket.step", confirm=f"BUILD {asset_id}")
```

In the script, read the STEP through the module global `INPUT_STEP`:

```python
from build123d import *

def build_part():
    base = import_step(INPUT_STEP)
    # …cut holes / add bosses on base…
    return base
```

`input=` first copies the STEP into a staging directory inside the revision; only a successful build atomically replaces `input.step` and updates its sha256, original filename and size. A failed build discards the staging copy and keeps the previous `input.step` and sha. `stored_input` always reads the sha of the file actually on disk; the revision stays rebuildable afterwards even if the original file is moved.

**Iterating:** call `model_write` to append a new revision for every script change, then `model_build`; do not overwrite old revisions. `model_show` shows each revision's prompt and geometry, which makes comparison easy.

### 5.2 Image → reference → model

```text
image(action="import", path="/path/sketch.jpg", name="lamp-base", confirm="IMPORT lamp-base")
# returns image_path (a workspace-relative path such as references/ref_.../image.png)
# or: image(action="generate", prompt="…", name="lamp-base", confirm="IMAGE lamp-base")
  → model_write(script, reference="<image_path>", confirm="WRITE lamp-base")
  → model_build → model_preview        # default inlines iso; attach="all" shows every view
```

When dimensions need acceptance, add `spec={...}` and an optional `mask="mask.png"` to the same `model_write`; `model_build` then returns `validation`. See [6.2 Dimension evidence and silhouette likeness](#63-dimension-evidence-and-silhouette-likeness). A spec bbox only checks the overall envelope: holes, slot widths, wall thickness and assembly clearances still need calipers, a slicer or a physical fit.

- `image(action="import")` reads only from the path you give and stores a copy in the workspace `references/`; `image(action="generate")` needs an OpenAI-compatible images API key. The `reference` of `model_write` must be a path **inside the workspace** (`image_path` is), and passing an external absolute path directly is rejected with `path_outside_workspace`. Provider-returned image URLs reject loopback and private addresses by default; for a local provider that returns such URLs, set `images.<id>.allow_private=true` explicitly (or return `b64_json`).
- Print3D **does not ship a vision model**. It is the host model that looks at the image; it reads proportions, hole positions and structure from the image, while Print3D stores the image on the revision and returns it side by side in the preview for comparison.
- What the image cannot show — the back, internal structure, exact dimensions — has to be added in the prompt, or you should switch to a drawing/STEP.

### 5.3 Blender: organic shapes, op programs and bpy scripts

```text
blender_scene(action="build", script, name="organic-shell", confirm="BLENDER organic-shell")
  → preflight: anything below Blender 4.2 fails with blender_too_old
  → runs the bpy script in background mode from an empty scene
  → exports all MESH objects as model.stl + model.glb and saves scene.blend
  → renders render_iso / front / top / right.png with Cycles
  → same geometry checks, spec/printability evidence and viewer
```

#### Op program examples

Long builds accept `background=True`: the tool returns a `job_id` immediately (poll `job_status`) and can be stopped with:

```text
blender_scene(action="cancel", job_id="j_…", confirm="CANCEL j_…")
```

Cancellation kills the Blender process tree and marks that revision `failed`; partial output is not attached to the revision. It applies only to builds started with `background=True`.

The table only compiles: the bpy script generated from `ops` still goes through the same safety check, export, repair, render and revision pipeline. `blender_scene(action="ops")` returns every verb's keys, defaults and one runnable example. The four build programs below were verified on a real Blender (watertight, bounding box matches the nominal size).

Scripts compiled from `ops` print `PRINT3D_OP i/N <verb>` before each step; the host reads stdout line by line, the result's `ops` lists each step's relative time (`at_s`), and a timeout error names the op it was stuck in. Blender concurrency defaults to 2 and can be changed with `PRINT3D_BLENDER_CONCURRENCY`; extra builds queue instead of competing for memory.

New open-top enclosure (90 × 60 × 35):

```text
blender_scene(action="build", name="enclosure-90", confirm="BLENDER enclosure-90", ops=[
  {"op": "box", "x": 90, "y": 60, "z": 35, "name": "shell"},
  {"op": "box", "x": 85.2, "y": 55.2, "z": 34, "at": [0, 0, 19], "name": "cavity"},
  {"op": "cut", "target": "shell", "tool": "cavity"},
])
```

Append a knob revision (Ø38 × 22, 1.2 chamfer, Ø6 shaft):

```text
blender_scene(action="build", asset_id="a_abc123", confirm="BLENDER a_abc123", ops=[
  {"op": "cylinder", "radius": 19, "height": 22, "name": "knob"},
  {"op": "bevel", "target": "knob", "width": 1.2, "segments": 4},
  {"op": "cylinder", "radius": 3, "height": 24, "name": "shaft"},
  {"op": "cut", "target": "knob", "tool": "shaft"},
])
```

L bracket (60 × 40 × 40, two Ø6.6 holes):

```text
blender_scene(action="build", name="l-bracket", confirm="BLENDER l-bracket", ops=[
  {"op": "box", "x": 60, "y": 40, "z": 5, "name": "base"},
  {"op": "cylinder", "radius": 3.3, "height": 13, "at": [-20, -10, 2.5], "name": "hole_a"},
  {"op": "cut", "target": "base", "tool": "hole_a"},
  {"op": "cylinder", "radius": 3.3, "height": 13, "at": [20, -10, 2.5], "name": "hole_b"},
  {"op": "cut", "target": "base", "tool": "hole_b"},
  {"op": "box", "x": 60, "y": 5, "z": 40, "at": [0, -17.5, 20], "name": "wall"},
  {"op": "unite", "target": "base", "tool": "wall"},
])
```

Rounded tray (80 × 60 × 18, upright edges only):

```text
blender_scene(action="build", name="rounded-tray", confirm="BLENDER rounded-tray", ops=[
  {"op": "box", "x": 80, "y": 60, "z": 18, "name": "shell"},
  {"op": "box", "x": 75.2, "y": 55.2, "z": 16.6, "at": [0, 0, 10.7], "name": "cavity"},
  {"op": "bevel_upright", "target": "shell", "width": 6},
  {"op": "bevel_upright", "target": "cavity", "width": 3.6},
  {"op": "cut", "target": "shell", "tool": "cavity"},
])
```

Run in an open Blender GUI:

```text
blender_scene(action="attach", port=9876, confirm="ATTACH 9876", ops=[
  {"op": "torus", "major_radius": 20, "minor_radius": 4, "name": "ring"},
  {"op": "paint", "target": "ring", "color": "#C0392B"},
  {"op": "smooth", "target": "ring"},
])
```

Call rules:

- Units are millimetres; parts sit on `z = 0` unless `at` says otherwise. An omitted `target` acts on the part touched last.
- `cut` / `unite` / `intersect` require `target`: the most recent object is usually the cutter, so omitting it cuts the wrong way.
- Pass exactly one of `script=` and `ops=`; `build` needs the exact `confirm="BLENDER <name|asset_id>"`. `attach` without a script is a read-only probe and needs no confirmation; `attach` with `script=` / `ops=` executes in the live GUI and writes a screenshot, so it needs `confirm="ATTACH <port>"`. `rollback` needs `confirm="ROLLBACK <asset_id>"`; a mismatch changes no revision. The op table covers primitives, transforms, modifiers, booleans, bevels and materials; vertex-level edits, imported meshes and per-face work still need `script=`.
- Suits chamfers, booleans, arrays, modifiers and Blender's own modelling tools; build123d is not involved.
- Requires Blender 4.2+ (4.0/4.1 are untested, 3.x lacks `wm.stl_export`). `print3d doctor` and `capabilities` report the version found.
- Only `MESH` objects are exported. Remember to delete helper objects used for boolean cuts, empties, cameras and lights, or they end up in the STL as well.
- Image input: `blender_scene(action="build", image="/path/ref.png", ...)`; the script receives the same path after `--` in `sys.argv`.
- Append a revision with `blender_scene(action="build", asset_id=<id>, confirm="BLENDER <asset_id>")`.
- One entry point: `build` creates a revision, `inspect` shows scene facts/evidence, `rollback` restores an older revision (later built revisions become `rolled_back`; files stay on disk; needs `confirm="ROLLBACK <asset_id>"`), `attach` drives an open Blender GUI (optional; a scriptless call is a read-only probe, a script call needs `confirm="ATTACH <port>"`), and `ops` returns the read-only verb table.
- `attach` needs `src/print3d/blender_addon.py` installed in Blender and the Print3D Bridge addon enabled (listens on `127.0.0.1:9876`). The addon writes a one-time token to `~/.print3d/bridge-token` (override with `PRINT3D_BLENDER_TOKEN_FILE`) and checks it on every execution; it only accepts loopback peers. The client also verifies the bridge identity and returns `available=false, reason="foreign_bridge"` when another bridge owns port 9876, pointing back to headless builds. Scripts pass the static safety check first; without a GUI `attach` returns `available=false` and headless `build` is unaffected. A scripted `attach` that actually ran reports `writes_performed=true`, instead of guessing from whether a screenshot came back.
- The old `blender_run` name is removed in 0.5.0: not registered, not callable; use `blender_scene(action="build", ...)`.
- Rendering defaults to `render="views"`: four 400×300, 16 spp Cycles views in about 5 seconds. `"hero"` is one 1200×900, 64 spp close-up; `"turntable"` renders eight orbit frames plus a GIF; `"none"` disables rendering. A failed render never fails the build; it shows up in `warnings` / `render.error`.
- `save_blend=False` skips `scene.blend`; internal callers such as `mesh_fit` already disable rendering.
- Geometry is repaired before export: duplicate vertices merged, normals recalculated, holes filled when possible. Edge counts before/after land in `facts.repair`; a mesh that cannot be closed is still blocked by the watertight gate.
- Scene facts (objects, vertices, faces, dimensions, hidden objects, materials, modifiers, bounding box) go into the revision's `build` record and are archived as `facts.json` in the revision directory.
- Pass `spec=` (dimension/feature declarations) to get an `evidence` block with geometry, dimensional and printability verdicts, measured the same way as build123d assets.
- Each run starts from an empty scene, so the `--factory-startup` default cube never leaks into the STL. Without the Cycles addon the render falls back to EEVEE and reports `render_engine_fallback` in `warnings`.

### 5.4 mesh_fit: generated mesh → real dimensions

Image-to-3D returns a shape, not dimensions. `mesh_fit` cleans up an existing mesh, scales it, centres it on the bed, decimates it and exports it:

```text
mesh_fit(
  asset_id="a_…",                 # or source="/path/model.stl"
  size_mm=[116, 101, 44],         # known XYZ dimensions: exact scaling
  name="product-shell",
  max_triangles=145000,
  confirm="FIT product-shell",
)
```

When you do not know all three axes and only the longest edge, use proportional mode:

```text
mesh_fit(source="/path/model.stl", max_dimension_mm=120, name="display-piece",
         confirm="FIT display-piece")
```

Details:

- `size_mm` and `max_dimension_mm` are mutually exclusive; passing neither raises an argument error;
- Internally it merges duplicate vertices, fills boundary holes and recomputes normals; after scaling it centres in XY, drops the bottom face to `z=0`, then decimates;
- `max_triangles` defaults to 145,000 so that the four-view preview renders in full; previews above 150,000 are sampled down to a wireframe — that is not a geometry limit;
- pass `image=` as well and `mesh_fit` also runs a **proportion check**: it derives the silhouette of the reference and compares its aspect with the model's two largest bounding-box dimensions; a deviation above 10% is recorded as `aspect` (`verdict: "warn"`, with `reference_ratio` / `model_ratio`). It is an orthographic front-view proportion check, not a shape check; refit with `size_mm=[x,y,z]` when it drifts.
- Dimensions come from vendor specs or your own measurement; never use the bbox of a generated mesh as the design dimension.

#### 3MF mesh editing: mesh_inspect / mesh_compare / mesh_hole_resize / mesh_repair

Besides STL/STEP assets you can read and edit `.3mf` files inside the workspace. All four tools are in the `all` tier:

```text
mesh_inspect(source="files/part.3mf", axis=2)     # read-only: object stats + hole candidates (hole_id)
mesh_compare(source_a="files/a.3mf", source_b="edits/b.3mf")   # read-only: vertices/faces/volume/watertight
mesh_hole_resize(source="files/part.3mf", out_path="edits/part-10mm.3mf",
                 hole_ids=[0], target_diameter_mm=10.0,
                 confirm="RESIZE edits/part-10mm.3mf")            # writes a new file
mesh_repair(source="files/part.3mf", out_path="edits/part-fixed.3mf",
            confirm="REPAIR edits/part-fixed.3mf", fix_normals=False)
```

- `source` / `out_path` are workspace-relative paths; source must exist and both must end in `.3mf`. Writing tools never overwrite the source (`out_path` cannot equal source) and re-parse the written file to verify it.
- Hole detection is a cross-section circle-fit heuristic, not B-rep semantics; a `hole_id` is valid only for the same `axis` / `num_planes` / `min_hole_diameter` / `min_confidence`, so pass `mesh_hole_resize` the parameters you used for `mesh_inspect`.
- 3MF metadata, slicer settings, thumbnails and per-triangle attributes are preserved; component-instance transforms are preserved but not interpreted — only mesh objects are edited.
- These tools work on file paths and do not create asset revisions; put the 3MF in the workspace and write to a new path when you want version tracking. Re-check dimensions/watertightness with `mesh_inspect` or `model_measure`.

#### The look-and-fix loop after generation

After a generation or Blender build, do not slice straight away: run `model_preview(quality="render")`, open the four views and the reference with the host's vision (`read_image`), and **list at least three concrete differences** (proportions, feature placement, symmetry, orientation, missing parts) before deciding whether to edit `ops`/the script or the dimensions. At most three rounds: a difference that survives two rounds means re-run `route` or ask the user. Quantify with `model_likeness`; "it looks like it" only counts once the render and the IoU have both been looked at.

### 5.5 Cloud generation: Tripo AI / Tencent Hunyuan 3D

A cloud provider is an async job: submit → poll → download → convert to STL → create asset → preview. Nothing has to run on your machine.

Multi-view: `images=[...]` takes 2–4 views in `front` (required), `left`, `back`, `right` order, or as `[{"view": "front", "path": "..."}, ...]`. Tripo and Hunyuan (`hunyuan` / `hunyuan_openai`) support it; `capabilities` lists each provider's `views`. `images` cannot be combined with `prompt`/`image`.

The local routes (parametric / Blender) take several reference pictures too, with a different meaning: `model_write(images=[...])` and `blender_scene(action="build", images=[...])` use the same view names (`front` required, 2–4 pictures) and store each one on the revision (`reference-<view>.<ext>`, recorded in `reference_meta.views`). **Pictures never drive the geometry**: parametric modelling still builds only from the script, and the value of several views is evidence — `model_likeness(asset_id=...)` derives a mask per stored view and compares each one when no `masks=` is passed, and a Blender build also adds the pictures to the scene as viewport-only image empties (never boolean operands or exports). Use `reference=` / `image=` for a single picture.

Before submission a same-object check compares every other view with the front one (silhouette IoU plus colour-histogram correlation). Clearly unrelated pictures are refused with `[invalid_argument] The images do not look like the same object...` and per-pair `iou`/`colour`/`score`; a weak but plausible set is accepted with `views_check.status="uncertain"` so the agent can double-check. When the pictures are unrelated, tell the user they do not meet the multi-view requirements (one object, same lighting, plain background, front view) instead of forcing the submission. `options={"verify_views": false}` skips the check, but the provider still charges credits.

```text
generate(action="cloud", provider="tripo", prompt="…", name="lamp-shade",
               confirm="CLOUD lamp-shade")
  → returns a job_id immediately
  → job_status(job_id)
  → resulting asset: model.stl, geometry checks, viewer
```

Optional `size_mm=[x,y,z]` or `max_dimension_mm`: after generation the same mesh fit runs automatically, landing directly in millimetres.

Configuration and caveats:

- Tripo uses `TRIPO_API_KEY`; Hunyuan uses `HUNYUAN3D_API_KEY` (OpenAI-compatible mode), and the older Tencent Cloud TC3 mode is supported too.
- Cloud meshes usually carry no physical units; the default `scale` of 1000 only aligns with vendor export habits; **adjust it against the generated bbox**.
- Each generation consumes provider quota; `usage` records fields such as `credits_consumed`.
- The prompt and reference image leave your machine and go to the corresponding provider; do not use the cloud path for sensitive images.
- Model downloads refuse loopback, private and link-local URLs by default; for a local or self-hosted provider set `providers.cloud.<id>.allow_private=true` explicitly.
- On failure, check `job.error.message` and `task_id`; poll timeout is controlled by the provider's configured `timeout_s`.

### 5.6 Self-hosted models: any command that can write STL

You can run TripoSR, Hunyuan3D, ComfyUI or similar models/services locally; Print3D downloads no weights and is not tied to a framework — it only invokes the command you configure. Any local command that reads a prompt/image and writes an STL can be plugged in:

```json
{
  "providers": {
    "local": {
      "triposr": {
        "adapter": "triposr",
        "mode": "image",
        "command": ["/opt/triposr/.venv/bin/python", "/opt/triposr/run.py"],
        "args": ["--image", "{image}", "--out", "{outdir}", "--name", "{name}"],
        "timeout_s": 600
      }
    }
  }
}
```

```text
generate(action="local", provider="triposr", image="/path/ref.png", name="scan-fix",
               confirm="LOCAL scan-fix")
  → background job; command runs in a clean env with cwd=<outdir>
  → must write <outdir>/mesh.stl (or print {"mesh": "/path/model.stl"} to stdout)
  → Print3D creates the asset, runs geometry checks, and attaches the reference
```

Placeholders: `{prompt}`, `{image}`, `{outdir}`, `{name}`, `{mode}`. `command` / `args` may be lists or strings; strings are split with `shlex` and never go through a shell. This is the "you trust local commands" boundary: do not configure scripts of unknown origin.

### 5.7 Modelling engines (`engine=`)

`model_write` stores a script for a **modelling engine** — the backend that executes it in `model_build`. This build ships the following engines and every example in 5.1 works unchanged (the default is `build123d`):

- `build123d` (default): parametric B-rep (Python + OpenCascade); script rules are in 5.1.
- `sculta` (formerly Forma): an external headless polyhedral engine. A Sculta script is in millimetres and must produce one part per revision; it exports a watertight mesh to STL and a planar-facet fallback to STEP. It does not import STEP: passing `model_build(input=...)` for a `sculta` asset is rejected; use `build123d` or `freecad` when you need STEP input. Requires a local Sculta CLI: `npm install -g sculta-3d` with `sculta` on PATH, or set `cad.sculta_path` in `config.json` to the executable.
- `freecad`: FreeCAD's headless Python engine (`freecadcmd`). A script uses FreeCAD's own modules (most often `Part`), works in millimetres and defines `build_part()` returning a Part shape (or a list of shapes). It exports `model.stl` / `model.step` and also accepts STEP input: use `Part.read(INPUT_STEP)` inside `build_part()`. Requires a local FreeCAD (`freecadcmd --version` working); on macOS `/Applications/FreeCAD.app` is found automatically, otherwise set `cad.freecad_path` in `config.json` to the executable. Allowed imports: `FreeCAD`, `Part`, `Sketcher`, `Draft`, `Mesh`, `MeshPart`, `Import`, `ImportGui`, `PartDesign`, `BOPTools`, `math`; `build_part()` is required and the other static limits match build123d scripts (see 5.1). Note that `Vector` comes from the `FreeCAD` module (`import FreeCAD as App; App.Vector(...)`), not `Part.Vector`.

`capabilities.engines` lists the registered engines (default first):

```json
{"name": "build123d", "available": true, "default": true, "parametric": true, "step_input": true, "outputs": ["stl", "step"], "version": "0.13.0"}
{"name": "sculta", "available": false, "default": false, "parametric": false, "step_input": false, "outputs": ["stl", "step"], "reason": "Sculta CLI not found", "hint": "..."}
{"name": "freecad", "available": true, "default": false, "parametric": true, "step_input": true, "outputs": ["stl", "step"], "version": "26.3.0"}
```

An available engine carries the `version` it reports; `reason` and `hint` appear only when it is unavailable. The `availability` block of `route` also includes `engines` (the engine names runnable on this machine right now) and `step_input` (the runnable engines that accept `model_build(input=...)`). STEP / hybrid availability is based on `step_input`, so FreeCAD alone can serve STEP without build123d.

- `model_write(script, name="cube", confirm="WRITE cube", engine="build123d")` picks the engine. The name is stored on the revision (`kind`) and returned as `engine` by `model_write` and `model_build`; every `model_show` revision row also carries `engine` (for non-parametric revisions it is that revision's kind, e.g. `blender` or `cloud`). Later `model_write(asset_id=...)` and `model_build` calls use that revision's engine — you do not repeat `engine=`.
- One asset belongs to one engine: a revision written with another engine is refused with `invalid_argument`; start a new asset instead. This keeps reviews within one revision history comparable.
- The engine owns its script language and static gate: build123d requires a top-level `from build123d import *` and allows only `build123d` and `math` (see 5.1); another engine accepts its own source.
- Everything after the build is engine-neutral: `model_build` still returns `model.stl` / `model.step` (when the engine exports it), `checks`, `validation`, `print_gate`, `viewer`; `model_measure`, `printability_check`, `slice` and the printer tools work on the files, not on the engine.
- An unknown `engine=` returns `adapter_unknown` with `details.available`. A registered engine whose dependency is missing stays in `capabilities.engines` with `available: false`, `reason` and `hint`; you can still store a script for it, but `model_build` fails that revision with the same hint.

The engine contract is the `Engine` protocol in `print3d/engines.py`; engines are registered in the `cad` bucket of the adapter registry. The built-in engines implement that protocol in Python; third-party engines join through `cad.engines` using the JSON protocol in 5.8. Do not confuse this with `recipe(engine=...)` (a recipe kind: `cad` or `blender`) or the `engine` field of `model_preview` (the renderer: `software-raster` or `blender-cycles`).

### 5.8 Config-declared third-party engines (`cad.engines`)

No Print3D source change is needed: declare an external command under `cad.engines` in `config.json` and it joins the built-in engines in `capabilities.engines`; call it with `model_write(..., engine="mycad")`. An engine can be an executable written in any language; Print3D talks to it through a subprocess and JSON.

```json
{
  "cad": {
    "engines": {
      "mycad": {"command": ["/absolute/path/to/mycad-bridge"], "parametric": true, "step_input": false}
    }
  }
}
```

`command` is an argv list (no shell); `command[0]` may be an absolute path or a path relative to the Print3D process's working directory (there is no shell PATH lookup). `parametric` and `step_input` are capability declarations (defaults `true` / `false`); a name starts with a lowercase letter and is at most 32 characters, and cannot shadow a built-in engine. Print3D writes each request to a temporary JSON file and runs `<command...> <request.json>`, reading one JSON object from stdout (logs go to stderr). Every request carries `"protocol": "print3d-engine/1"` and `"action"`:

| action | request fields | expected response / side effect |
| --- | --- | --- |
| `probe` | — | `{"available": true}`, or `{"available": false, "reason": "...", "hint": "..."}` |
| `check` | `source` (the source text) | `{"ok": true, "errors": [], "warnings": []}`; non-empty `errors` rejects the save (items may be strings or `{"message": "..."}`) |
| `build` | `source_path`, `workdir`, `input_step` (nullable), `timeout_s` | write STL to `<workdir>/model.stl` (optionally also `model.step`), then return `{"ok": true, "checks": {...}}` |

A failed `build` returns `"ok": false` and may explain with `error` / `hint`; a non-zero exit, non-JSON stdout, or success without `model.stl` is a failure. Passing `model_build(input=...)` to an engine with `step_input: false` is rejected. Print3D enforces a 64KB source cap for every engine; `check` and `probe` each have a 15-second timeout. After the build, the same validation, `print_gate`, slicing and printing flow applies.

### 5.9 See, install and upgrade engines

```bash
print3d engines                     # engine status: version, executable, install command (JSON)
print3d engines install build123d   # install or upgrade build123d (pip or uv)
print3d engines install sculta      # install or upgrade sculta-3d globally (npm)
print3d engines install freecad     # no automatic install: prints the download hint
```

`print3d engines` reuses the `capabilities.engines` probe and adds `executable` (the interpreter for build123d) and `install` (only for engines we can install automatically). Only two engines can be installed/upgraded automatically: `build123d` (installed into the probed `cad.python` interpreter, or Print3D's own interpreter when none is configured, via that interpreter's `pip install --upgrade "build123d>=0.9,<0.15"` — this updates the engine only and leaves Print3D itself alone; when that interpreter has no pip it uses `uv pip install --python <that interpreter> --upgrade "build123d>=0.9,<0.15"`) and `sculta` (`npm install --global sculta-3d`). FreeCAD is a desktop application: `print3d engines install freecad` returns `invalid_argument` with the download URL; third-party engines declared in `cad.engines` are installed by their own means. **Install commands run only when this CLI command is invoked explicitly** — `print3d serve` and MCP tools never install software.

Engine probes are briefly cached: the `capabilities` readiness snapshot for 60 s and the build123d version probe for 300 s; third-party `cad.engines` engines are cached for 60 s only when available (unavailable results are not cached). The sculta version is cached by executable mtime/size. If a fixed environment still shows the old result, wait for the cache to expire, restart the server, or run `print3d engines install ...` (which clears capability caches).

When build123d is missing, `print3d doctor`'s `cad` check is a `warn` (it does not affect the doctor's `ok`) and its fix command is `print3d engines install build123d` (in 0.9.0 and earlier this check was a `fail`; since 0.9.1 it is a `warn`). That check only covers build123d: installing FreeCAD does not turn it into `pass`; use `print3d engines` for the full engine list. Besides the existing `cad` check, `print3d doctor` adds an `engine:<name>` check for every non-default engine: `pass` when available, `warn` when missing (it does not affect the doctor's `ok`). If **no** modelling engine is available at startup, `print3d serve` prints one hint to stderr (telling the user to run `print3d engines`) without polluting the stdio JSON-RPC stream.

---

## 6. Preview, drawings and export

### 6.1 Four-view preview

`model_preview(asset_id, revision="", quality="raster", attach="iso")` renders the STL into ISO / FRONT / TOP / RIGHT views and returns them to the host as image content. `quality="raster"` (the default) uses the software rasteriser in milliseconds; `quality="render"` renders with the local Blender Cycles engine (fixed 400×300 four-view preset, about 5–10 seconds). The response's `engine` field names `software-raster` or `blender-cycles`; when Blender is unavailable it falls back to the raster preview and reports `render_error`. `attach` controls inline images: `iso` (default, one image), `all` (every view plus the concept reference), `none` (paths only); the files are always written under `cache/previews/`. It only writes the cache and does not change the asset, so it needs no `confirm`.

With `attach="all"` and a reference on the revision, the concept image and the render come back side by side for comparison; the default inlines one image to keep the context small. Re-run it if a preview is missing or you want another size; it is not a deliverable.

### 6.2 Dimension evidence and silhouette likeness

0.2.0 added two **optional** evidence layers; 0.3.0 adds hole/wall features and revision comparison on top. Neither changes modelling, slicing or printing; without `spec` the old workflow is unchanged.

0.2.0 introduced revision-stored `spec.json` / mask files with SHA-256 records, STL-based dimension and volume measurement through `model_validate`, automatic validation during builds, one-view `model_likeness` with overlays, and profile-specific completion criteria. 0.3.0 adds `features` (holes/walls), `model_measure` and `model_diff`; see [“Version history” in the README](../README.en.md#version-history) for the full change list. Operating details follow.

```text
model_write(..., spec={...}, mask="mask.png")   # stored with the revision
model_build(...)                                  # returns validation automatically
model_validate(asset_id)                          # recompute dimensions/features
model_measure(asset_id)                           # walls, holes (STEP/STL fallback), gaps
model_diff(asset_id, from_revision, to_revision)  # geometry delta between revisions
model_fit(asset_a, asset_b, checks=[...])        # clearance/interference/hole-shaft fit
model_assembly(parts=[...], gap_mm=0.2)          # multi-part contact graph
model_likeness(asset_id)                          # one-view IoU + overlay
```

#### Task profiles

`spec.profile` decides what counts as complete:

| profile | Dimension gate | Visual evidence | Human review |
| --- | --- | --- | --- |
| `concept` | off | off | required |
| `photo_replica_planar` | at least one named dimension | required by default | required |
| `organic_reference` | off | required by default | required |
| `parametric_part` | at least one named dimension | off | not required |
| `assembly` | at least one named dimension | off | required |

#### Example spec

```json
{
  "schema_version": 2,
  "profile": "parametric_part",
  "dimensions": [
    {
      "id": "overall_width",
      "measure": "bbox_x",
      "nominal_mm": 120.0,
      "tolerance_mm": 0.5,
      "source": "user",
      "required": true,
      "note": "caliper measurement, including both ears"
    }
  ],
  "features": [
    {"id": "mounting_hole", "type": "hole", "diameter_mm": 3.4, "count": 4, "tolerance_mm": 0.2, "source": "user"},
    {"id": "bore", "type": "hole", "diameter_mm": 10.0, "count": 1, "position_mm": [0, 0], "position_tolerance_mm": 0.3, "source": "user"},
    {"id": "wall", "type": "wall", "min_mm": 2.0, "tolerance_mm": 0.3, "source": "user"}
  ]
}
```

- `measure` supports only `bbox_x`, `bbox_y`, `bbox_z`, `bbox_max`, `bbox_min`, `volume_cm3` (aliases `width`/`depth`/`height`/`max_extent`/`min_extent`/`volume`).
- These are axis-aligned envelopes in STL coordinates, **not** hole positions, slot widths, wall thickness or assembly clearances. Use `features` (v2) or `model_measure` for those; do not infer them from a bbox.
- `schema_version=2` adds `features`: `hole` matches by diameter (±`tolerance_mm`, default 0.1) and count; `position_mm: [x, y]` is allowed only with `count=1` and matches the hole-axis projection in XY (`position_tolerance_mm`, default 0.5). `wall` compares the p5 ray-cast thickness with `min_mm`. v1 specs stay readable and are upgraded to 2 when saved.
- With STEP, holes and planar gaps come from B-rep. Without STEP, holes fall back to closed Z-axis section loops in the STL; only holes parallel to Z are found, cylindrical pockets read as blind holes, and the result is labelled `method=stl_sections`.
- A required dimension with `source=measured` or `user` blocks when out of tolerance; `listing`/`assumed` only warns.
- Pass the spec inline or via `spec_path` to a workspace JSON file; either way it is copied into the revision as `spec.json` with a sha256.

#### Validation status

`model_validate` / `model_build.validation` returns:

- `pass`: every required trusted dimension is within tolerance (`complete` may still be false while visual evidence or human review is outstanding);
- `warn`: only non-blocking dimensions are out (`listing`/`assumed`, or `required=false`);
- `needs_evidence`: a required dimension cannot be measured; `model_validate` also returns this when no spec exists;
- `fail`: a required measured/user dimension is out, `blocking=true`.

`complete=true` only means the current evidence contract is satisfied; `remaining_evidence` lists what is still outstanding. `photo_replica_planar`, `organic_reference` and `assembly` also require human review, so numbers alone cannot declare acceptance. A missing mask does not change `validation.status`, but remains in `remaining_evidence`; `model_validate` does not score `model_likeness` for you.

#### Silhouette comparison

`model_likeness` compares one declared view with a mask:

```text
model_likeness(asset_id="a_…", view="front", mm_per_px=0.25)
```

- White/opaque is the object, black/transparent is background; holes must stay visible;
- without `mm_per_px` the result is `shape_only` and does not measure size;
- `iou` is the declared view's raw value; `shape_iou` is diagnostic; `better_pose` only suggests rotation/mirror and never replaces the IoU;
- `severity` is heuristic; `advisory=true`, `blocking=false`, so it never blocks slicing automatically;
- the result includes the reference and an overlay PNG. The overlay is cached under `cache/likeness/`; the asset is not changed;
- multi-view: pass one mask per view with `masks={"front": "front.png", "top": "top.png"}`. The result has `views[]`, `mean_iou` and the weakest `worst_view`, with one overlay per view;
- when a revision carries several reference views (`model_write(images=...)` / `blender_scene(images=...)`), `model_likeness` derives one mask per view and compares all of them without `masks=`;
- when no mask is given but the revision carries a reference image (or `image=` is passed), `model_likeness` **derives a mask from the picture** (alpha first; otherwise border-estimated background + Otsu + largest component) and reports `mask_source: "derived:<method>"` plus `mask_derived`. If the silhouette cannot be separated it fails with `not_found` and tells you to pass `mask=`; auto-masking suits clean product shots and renders;
- on an organic route (`concept` / `organic_reference` / `photo_replica_planar`) whose `route_check` is `ok`, **report `mean_iou` (or the declared view's `iou`) before slicing**; `model_report` records it. Fix the geometry or regenerate before slicing a low IoU;
- without a scale or a known-size plane, do not supply an absolute `mm_per_px`.

#### Feature measurement and revision diff

`model_measure` measures one revision; `model_diff` compares two revisions:

```text
model_measure(asset_id="a_…", revision="v002")   # bbox/volume + walls + STEP holes/gaps
model_diff(asset_id="a_…", from_revision="v001", to_revision="v002")
```

- `model_measure` reads holes and planar gaps from `model.step` first. Without STEP, holes fall back to Z-axis STL sections (`source=stl_fallback`) while planar gaps still require STEP; `walls` always works. `min_feature_mm` is the smaller of the wall p5 and the smallest planar gap.
- Wall thickness is a ray-cast estimate (p5 is conservative and now carries `confidence`), not a CAD tolerance. With STEP, holes are classified from cylindrical faces; outer cylinders are excluded, while chamfers/counterbores may be over-counted. The STL fallback finds Z-axis holes only.
- `model_diff` reports volume/bbox/triangle changes plus sampled surface distance (mean/p95/max). It is a sampled distance, not a CAD deviation.
- `model_fit` compares two revisions (`asset_a` / `asset_b`) in one STEP coordinate frame: minimum distance, interference volume, and parallel hole/shaft pairing. `checks` accepts `clearance` (closest approach), `interference` (common volume) and `hole_shaft` (hole minus shaft diameter, plus axis offset). Missing STEP, no pair, or no declared check yields `needs_evidence`; unknown is never treated as a pass.
- `model_report` writes a self-contained `report.html` with the spec verdict, measured dimensions/features, wall confidence, printability and latest slice; open it in a browser and print to PDF. It organizes evidence, not a compliance certificate.
- When a spec has `features`, `model_validate` runs the same STEP/STL measurement; the feature status is `needs_evidence` only when neither STEP nor STL can supply hole evidence, never a false failure.

### 6.2.1 Splitting for assembly (`model_split`)

`model_split(asset_id, cuts=[{point, normal}], gap_mm=0.2, connector={type:"dowel", diameter, depth, clearance})` cuts a built parametric revision along 1–3 planes. Every piece becomes **its own asset** (own `model.stl` / `model.step` / viewer), each cut face is pulled back by `gap_mm/2` per side so the pieces assemble with clearance, and with `connector` one **coaxial** dowel hole is drilled per mating face (hole = pin + clearance on both sides, drilled from the same base point so the gap cannot misalign them).

The semantics are physical: two parallel planes make three pieces; a plane that misses a piece leaves it whole and the tool reports actual vs expected piece counts. The result carries `parts[]` (asset, hole count, volume, viewer per piece) and `assembly` (the contact graph, reusing `model_assembly`). **Only build123d revisions can be split**: a mesh has no reproducible cut history and is refused with a hint to use a Blender script. Seam position, pin diameter and tolerance remain the caller's decision; the tool never guesses where to cut.

`model_assembly` measures every pair of 2–6 built parts with the same STEP distance: `min_distance_mm <= gap_mm` is `contact`, shared volume is `interference`, otherwise `clear`; a missing STEP yields `needs_evidence`. It does not do kinematics or tolerance analysis. Pass `pairs=[{id, a, b, min_gap_mm, allow_overlap, required}]` to judge declared interfaces: interference without `allow_overlap`, or a gap below `min_gap_mm`, fails; `required=false` records a warning only; `a`/`b` accept asset_id or asset_id@revision, or a list: the gap is the minimum across combinations, interference is summed, and any interpenetrating combination fails. Only listed interfaces are accepted or rejected; unlisted relationships are measured but not judged.

Recommended order: `model_write(spec, mask) → model_build → model_validate → model_measure` (when detail is needed) `→ model_fit` (mating parts) `→ model_assembly` (multi-part) `→ model_report` (when a record is needed) `→ model_preview → model_likeness → human review → printability_check → slice(action="plan")`. Fix the script or the evidence when dimensions fail; do not treat `build.ok` as acceptance.

### 6.3 Interactive viewer

On a successful build (`model_build`, `blender_scene`, `mesh_fit`, `generate(action="local")` / `generate(action="cloud")`) a viewer is generated automatically:

```text
assets/<asset_id>/viewer.html
assets/<asset_id>/<model-name>-viewer.html   # hard link with the same name; the tab title shows the model name
```

One asset has exactly one viewer. Every built revision is embedded while the combined triangle count fits the viewer budget; a longer history keeps the newest revisions that fit, and the dropdown in the top-right corner switches between them. Once open it supports rotate, pan, zoom, double-click to reset, spin, screenshot and STL export. It is a single file with no CDN and no server, so you can send it to someone directly.

To refresh it by hand or pick a default revision:

```text
model_view(asset_id, revision="v001", confirm="VIEW <asset_id>")
```

### 6.4 Drawings

```text
model_drawing(asset_id, confirm="DRAWING <asset_id>")
  → drawing.svg / drawing.dxf
```

Third-angle four views (front/top/right/iso); the orthographic views carry dashed hidden lines, while the isometric view omits them by convention; 1:1 real millimetres, with view labels. Good for showing a conventional drawing to a supplier or a colleague; the geometry still comes from the STEP.

### 6.5 Export

```text
asset(action="export", asset_id, artifact="stl", confirm="EXPORT <asset_id>")
asset(action="export", asset_id, artifact="step", confirm="EXPORT <asset_id>")
asset(action="export", asset_id, artifact="script", confirm="EXPORT <asset_id>")
asset(action="export", asset_id, artifact="svg" | "dxf", confirm="EXPORT <asset_id>")
```

`artifact` only accepts `stl`, `step`, `script`, `svg`, `dxf`; the default destination is the workspace `exports/`. `out_path` must also resolve inside the workspace — export cannot be used to overwrite files outside it.

G-code does not go through `asset(action="export")`: slicing output lives at `slices/<slice_id>/plate_1.gcode` and statistics at `slices/<slice_id>/statistics.json` (whether statistics are written depends on the slicer).

---

## 7. Printability check and orientation

Two read-only tools; no `confirm` needed, and no asset changes:

```text
printability_check(asset_id, target="u1", revision="")
orientation_plan(asset_id, target="u1", limit=3)
```

`printability_check` reports:

- watertightness: `watertight`, `boundary_edges`, `nonmanifold_edges`, `degenerate_triangles`; a non-watertight mesh raises a `not_watertight` error and loses points;
- bbox / volume;
- overhang area above 45° and its share;
- support volume estimate;
- bed contact area and whether it exceeds the target bed;
- thin-wall estimate (ray casting; 5th-percentile minimum, share of area below 1.2 mm);
- a 0–100 score plus actionable issues / hints.

`orientation_plan` enumerates 24 axis-aligned orientations (6 down axes × 4 planar spins), ranks them by overhang, support estimate, height and bed contact, and returns the recommended rotation matrix, `down_axis`, `spin_deg` and candidate metrics. It is a recommendation and **never rewrites the asset**; apply the recommended rotation in your slicer or script, then re-run the check.

`design_rules(process="fdm"|"resin")` returns manufacturer design limits with provenance: FDM rules come from the Prusa Knowledge Base and resin rules from Formlabs' Form 4 design specifications. By default only `value_source: "source"` rules are returned; conservative internal defaults (such as hole clearance) are hidden behind the `withheld` counter and only appear with `include_defaults=true`. The tool reports constraints and never modifies a model.

The score is a geometric heuristic, not FEM, and does not replace a real slice. Thin walls are a ray-sampling estimate, and support volume is estimated as "overhang area × height × 0.25"; the slicer's figure is authoritative for the final support.

Recommended order:

```text
model_build → printability_check → (if problems) orientation_plan → edit script/reorient
→ printability_check → slice(action="plan")
```

---

## 8. Slicing

The slicer is an external process: Print3D only invokes the OrcaSlicer CLI you installed; it does not link against or distribute GPL code, and does not modify your vendor presets.

### 8.1 Configuring a slicing target

Add a target under `targets` in `<workspace>/config.json`:

```json
{
  "targets": {
    "u1": {
      "printer_model": "Snapmaker U1",
      "slicer": "orca",
      "slicer_path": "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
      "machine": "/path/to/profiles/u1/machine.json",
      "process": "/path/to/profiles/u1/process.json",
      "filament": ["/path/to/profiles/u1/filament.json"],
      "overrides": {"layer_height": "0.20"},
      "timeout_s": 900
    }
  }
}
```

Key fields:

| Field | Purpose |
| --- | --- |
| `printer_model` | Must match the printer's configured `model`; `send` cross-checks it |
| `slicer` / `slicer_path` | Slicer type and absolute CLI path |
| `machine` / `process` / `filament` | Orca preset paths; flattened single-file profiles also work |
| `overrides` | Fixed process overrides, such as layer height |
| `timeout_s` | Timeout for the external slicing process |

Paths must be absolute, and the files must exist and be readable. `slice(action="capabilities")` tells you whether each target is `ready`, along with the slicer version and bed size.

### 8.2 Dry run first

```text
slice(action="capabilities")
slice(action="plan", asset_id="a_…", target="u1",
           options={"material": "PETG", "layer_height": 0.24})
```

`slice(action="plan")` writes no files and returns: the resolved presets, the command that would run, geometry checks, a parameter summary, and the **exact confirmation string** `slice(action="run")` needs (of the form `SLICE <asset_id> u1`).

Both `slice(action="plan")` and `slice(action="run")` are watertight-gated: an STL with boundary or non-manifold edges (or no triangles) returns `not_printable` instead of being sliced. Pass `allow_open=True` only for a deliberately open surface; `model_build` / `blender_scene` report `print_gate` or a geometry verdict earlier in the loop. Pass `require_checkpoint=True` to also require a validation checkpoint whose spec hash matches the revision and whose status is `pass` or `warn`: `model_build` records one whenever a spec exists, editing the spec makes the old checkpoint stale, and `blender_scene(action="inspect")` reports `validation`, `validation_stale` and the reason.

### 8.3 Running and inspecting

```text
slice(action="run", asset_id="a_…", target="u1",
          confirm="SLICE a_… u1",
          options={"material": "PETG", "layer_height": 0.24,
                   "infill": "gyroid", "infill_density": 30, "strength": "strong"})
  → job_id
slice(action="inspect", slice_id="s_…")
```

`slice(action="inspect")` returns the layer count, estimated time, filament, `printer_model`, the G-code path and warnings. When slicing fails, look at the job's stderr and the `slice(action="inspect")` warnings first, then at the preset paths / slicer version.

In a slice record, `options` is the **request as submitted**, `effective_options` is the normalised value with slot/material inference applied, and the `effective` block carries the provable profiles, G-code statistics and warnings (`complete=false` means no full preset resolution); older records may not have `effective_options`. Failed revisions are also unreadable for `printability_check`, `orientation_plan`, `model_measure` and `model_fit`.

Control keys inside `options` are parsed strictly: `allow_open` must be a JSON boolean (`"false"`, `0` and `1` are rejected), `require_checkpoint` must be a JSON boolean, `slot` must be an integer or integer string, and `timeout_s` must be a finite non-negative number (numeric strings are accepted). Invalid values return `invalid_argument` before any model is loaded.

Successful slices are reused by default: the cache key covers the STL content, every preset file the slicer actually reads (including same-directory `inherits` parents), the slicer binary and all parameters, so an identical request copies the G-code back from `<workspace>/cache/slices/` instead of running the slicer again — `slice(action="inspect")` metadata then carries `reused: true` and `cache: "hit"`. The cache is pruned to a 256 MB cap and entries older than 6 hours are dropped on the next write; deleting `cache/slices/` forces a full re-slice. Two cases are never reused and still slice for real: targets configured with `datadir` (the user preset tree is not content-hashed, so identical inputs cannot be proven), and presets whose `inherits` parent is outside the leaf's directory (a cross-vendor/shared inheritance chain cannot be fully hashed; a cold slice is safer than a wrong hit). Only identical inputs are reused — never a different target or parameter set.

### 8.4 Common parameters

| Parameter | Values / meaning |
| --- | --- |
| `material` | PLA / PLA+ / PETG / ABS / ASA / TPU / PC / PA and so on; nozzle and bed temperatures are matched automatically |
| `layer_height` | 0.05–1.0 mm |
| `infill` | grid / gyroid / honeycomb / cubic / concentric / triangle / line / rectilinear / zigzag / crosshatch / lightning / adaptivecubic / supportcubic |
| `infill_density` | 0–100%; `-1` inherits the preset |
| `strength` | `light` / `normal` / `strong`, mapped to wall count and top/bottom layer count; `walls`, `top_shells` and `bottom_shells` can also be passed individually |
| `bed_temp` / `nozzle_temp` | Explicitly override the material's default temperatures |
| `build_plate` | `textured_pei` / `smooth_pei` / `cool_plate` / `engineering_plate` / `supertack` / `textured_cool` |
| `flow_ratio` | 0.5–1.5, written to `filament_flow_ratio` |
| `pressure_advance` | 0–0.2, written to `pressure_advance` and enabled |
| `line_width` / `outer_wall_line_width` / `inner_wall_line_width` / `top_surface_line_width` | Line widths in mm; read flow and line width together |
| `arc_fitting` | Whether to emit G2/G3 arcs; enable it when Klipper supports it — rounder holes, smaller files |
| `fan_speed` / `aux_fan_speed` / `fan_first_layers` | Part fan, auxiliary/chamber fan, and turning the fan off for the first layers |
| `printer` + `slot` | Bind a printer and a filament slot; the slot's material/colour is picked up automatically, and a material conflict is rejected |

Material temperatures are mapped automatically from `material`; for fine-tuning, override them explicitly with `bed_temp` / `nozzle_temp`. The bed temperature can be overridden manually with `bed_temp`; when untouched it defaults to 65 °C, and supplying `material` keeps the material-mapped value. The Bambu Studio slicer's built-in start gcode falls back to 35 °C without an override (which delaminated PLA on an A1 on 2027-01-02), so Print3D always supplies an explicit bed-temperature override for it. For multi-toolhead and filament slot configuration on the U1, see §9.3.

### 8.5 Common slicing problems

- **`slice(action="capabilities")` shows a target that is not ready**: nine times out of ten a `machine` / `process` / `filament` path is wrong, or the slicer path is. Confirm each file's existence with absolute paths first.
- **Slicer segfault / preset load failure**: a vendor-customised Orca build may not be compatible with the headless CLI; switch to upstream OrcaSlicer, or flatten the profile (remove `inherits`, expand vendor placeholders).
- **Sliced output exceeds the bed**: `slice(action="plan")` checks the bed; look at the bbox with `printability_check` first, then consider scaling or a different orientation.
- **G-code is empty / no statistics**: check `warnings` in `slice(action="inspect")` and the job stderr; some slicers do not write `statistics.json`, in which case the layer count and filament are parsed from the G-code header.

---

## 9. Printers and sending a print

**Hardware-verified machine: Snapmaker U1** (Moonraker, 4 toolheads, textured PEI). It is the example below; on other Klipper / Moonraker machines just change `base_url` and `model`, and on multi-toolhead machines configure `toolheads` and `slots` for the actual number of heads.

### 9.1 Configuring a printer

`printers` is an array, one object per machine. Moonraker / Klipper example:

```json
{
  "printers": [
    {
      "id": "u1",
      "adapter": "moonraker",
      "base_url": "http://192.168.1.50:7125",
      "model": "Snapmaker U1",
      "toolheads": 4,
      "slots": [
        {"material": "PLA", "color": "#8C9099", "name": "Matte Grey"},
        {"material": "PLA", "color": "#000000", "name": "Matte Black"},
        {"material": "PETG", "color": "#FFFFFF"}
      ],
      "build_plate": "textured_pei",
      "timeout_s": 30
    }
  ]
}
```

You can also write it with a tool instead of editing by hand:

```text
printer(action="save", printer_id="u1", adapter="moonraker", base_url="http://192.168.1.50:7125",
             model="Snapmaker U1", toolheads=4, build_plate="textured_pei",
             confirm="SAVE PRINTER u1")
```

`printer(action="save")` upserts by `printer_id` and merges by default (`mode="merge"`): only the fields you pass change; omitted `slots`, `http`, `model`, `enabled` and friends keep their values. Pass `mode="replace"` to reset the printer to exactly this call. `printer(action="remove", printer_id="u1", confirm="REMOVE PRINTER u1")` deletes. The tool no longer accepts `api_key_env`, `access_code_env` or `password_env`: set `PRINT3D_PRINTER_<ID>_<ROLE>` (non-alphanumerics in the ID become `_`, then upper-case; ROLE is `API_KEY` / `ACCESS_CODE` / `PASSWORD`), or put the value under `printers.<id>.<role>` in `secrets.json`; old fields are ignored. A printer that has credentials cannot be moved to another `base_url` with `printer(action="save")` (same-origin only); an operator must edit `config.json` to change the address.

### 9.2 Adapters

| Adapter | Fits | Notes |
| --- | --- | --- |
| `moonraker` | Klipper / Snapmaker U1 and so on | `/server/files/upload` + `/printer/print/start`; supports configured G-code calibration commands and JSON calibration factors |
| `octoprint` | OctoPrint | `/api/files/local` + `/api/job` |
| `bambu_lan` | Bambu LAN mode | Status/cancel go over MQTT/TLS; sending a print hands off through Bambu Connect: `build_3mf` packs the G-code → `*.gcode.3mf` in the slice directory → the official URL scheme `bambu-connect://import-file?path=…&name=…&version=1.0.0` (recent firmware refuses third-party direct start commands, Bambu Connect is the official channel); with Bambu Connect not installed the send is refused with install guidance; a handed-off print record is labelled "handed off to Bambu Connect — awaiting the printer"; verified end to end on a Bambu Lab A1 (slice → handoff → Connect import → send → physical print, with the 65 °C bed default and dynamic flow calibration + bed leveling taking effect); `cancel` and `flow_calibrate` are not hardware-verified and X1 / P1 are unverified; `probe_slots` returns a structured unavailable notice without crashing or clearing the configured slot table (maintain slots with `printer(action="save")`) |
| `prusalink` | PrusaLink | HTTP Digest; the password is the one on the printer screen, not an API key |
| `http` | Unknown / in-house printers | Endpoints, field paths and state names all live in configuration; no code changes needed |

Bambu LAN needs `serial`; put the access code under `printers.<id>.access_code` in `secrets.json` or in `PRINT3D_PRINTER_<ID>_ACCESS_CODE`. PrusaLink's `username` defaults to `maker`; put its password under `printers.<id>.password` or in `PRINT3D_PRINTER_<ID>_PASSWORD`.

Bambu LAN verifies MQTT/TLS and implicit-FTPS certificates and hostnames by default. For a self-signed certificate point `printers[].tls_ca_file` in `config.json` at a PEM CA file, or explicitly set `printers[].tls_insecure: true` on a trusted LAN. Both are operator-only settings: `printer(action="save")` cannot set or clear them.

### 9.3 Toolheads and filament slots

- `toolheads` accepts 1–9; multi-nozzle machines number by physical toolhead, single-nozzle AMS by slot.
- `slots` describes each slot's `material` / `color` (`#RRGGBB`) / `name`; the optional `toolhead` field explicitly declares which physical head a slot belongs to.
- When slicing, pass `printer="u1", slot=1`: the slot's material is picked up automatically, `Tn` is generated, and a material conflict fails immediately.
- `send` checks materials slot by slot against the `Tn` actually used in the G-code; with no `slots` it warns but still checks the `toolheads` limit.

### 9.4 Sending a print

```text
printer(action="status", "u1")                       # confirm idle / model first
send(slice_id="s_…", printer_id="u1", confirm="PRINT u1 s_…")
send(..., start=false)                     # upload only, do not start
printer(action="cancel", "u1", confirm="CANCEL PRINT u1")
```

`send`'s preconditions: slicing succeeded, the G-code exists, the printer is online in **idle / ready / standby / operational / finished** (an `unknown`, `offline`, `error` or `preparing` state is refused; unknown no longer counts as idle), the slicing target's `printer_model` matches the printer's `model`, and the filament slots match. If any one fails it refuses outright and does not retry automatically. Printer HTTP clients do not follow 3xx redirects, so an API key or custom header is never forwarded to another origin.

`start=true` by default, so printing starts right after upload. A real print is an irreversible physical action, so the first time:

1. `send(..., start=false)` to upload only;
2. confirm the filename and preview on the printer screen;
3. then start from the screen, or call `send(..., start=true)` again.

### 9.5 Automatic flow calibration

`send(..., flow_calibrate=True)` runs the printer configuration's `flow_calibration.enable_gcode` before starting. For a Snapmaker U1, for example, it is configured as:

```text
SET_PRINT_PREFERENCES FLOW_CALIBRATE=1
```

The printer then runs `SM_PRINT_FLOW_CALIBRATE` inside `PRINT_START`. Generic Klipper can substitute its own macro. The command can only be set while idle; the firmware rejects it during a print. If it is not configured, or the adapter does not support it, you get an explicit error rather than a silent skip.

`flow_calibration.enable_gcode` / `disable_gcode` are operator-only `config.json` fields (`printer(action="save")` cannot set them or accept arbitrary G-code, and saving other fields keeps the configured values); `flow_calibration.factors_url` must be same-origin with `base_url`.

With multiple colours it de-duplicates by **physical toolhead**: multi-toolhead machines calibrate each head they use, while single-nozzle multi-colour calibrates once. `trim_unused_tools` + `tool_macros` can strip preheat/prime/calibration lines for unused toolheads from the start G-code, but only macro names listed in the configuration are matched.

---

## 10. Asset Hub

The more you build, the more "what was that bracket called again?" matters. The Asset Hub keeps every model, reference image, slice and print record in the workspace in a SQLite index (`<workspace>/catalog.db`) with full-text search, status/tag management and a local web dashboard. **The disk stays the source of truth** (§4): the index can be rebuilt from `assets/`, `references/`, `slices/` and `jobs/` at any time, and deleting `catalog.db` loses no assets.

### 10.1 Index and automatic sync

- Every operation that writes `asset.json` (modelling, building, renaming, status, tags…) syncs the index afterwards; an index failure is logged only and never blocks the main flow.
- `asset_reindex` rebuilds everything, idempotently: broken manifests or invalid `asset_id` values are skipped and counted in `skipped`, deleted assets lose their rows; the dashboard also rebuilds once on startup.
- Index scope: models (`assets/`, writable through governance) plus read-only derived records from references (`references/`), slices (`slices/`) and print jobs (`jobs/*/job.json` with `kind=print.send`). Derived records come from their own `meta.json` / `slice.json` / `job.json`; records with mismatched IDs, path escapes or unknown states are skipped and counted in `skipped`. Write tools and `asset_reindex` never touch those sources.
- Relations: a reference links to its model by the revision's `reference` metadata (`reference_id` first, then `sha256`); a slice links to its model by `asset_id`; a print record links to its slice by `slice_id` and through it to the model. Relations are queryable from both sides and shown only in the dashboard drawer; no MCP tools or parameters are added.
- Provenance records are append-only: when, which tool, which call touched which asset. `asset_status` / `asset_tag` / `asset_rename` record their own tool names; `model_write`, `generate`, `blender_scene`, `mesh_fit` and `model_split` also record their real source tool when adding a revision. Assets created before the hub shipped may have no provenance records — expected degradation; search still works.
- The full-text index is FTS5 trigram over `asset_id`, name, tags and prompt; a complete valid asset ID goes straight to a primary-key exact lookup, and queries shorter than 3 characters fall back to LIKE (searching ID, name, tags and prompt only, never `meta` build logs). Chinese matches by substring.
- Controlled writes (status, tags, rename) serialise read-modify-write under the same cross-process file lock as `AssetStore`, keeping manifest, index and provenance writes in the same order.

### 10.2 MCP tools

| Tool | What it does | Confirmation |
| --- | --- | --- |
| `asset_search` | Full-text search (names, tags, prompts, `asset_id`, Chinese and English), with status and tag filters, sorting and cursor pagination | read-only |
| `asset_detail` | One asset's full record: entity, every revision (prompts, checks, artifacts), provenance timeline; pass `compact=true` to omit build logs and other bulky fields | read-only |
| `asset_list` | Revision list; goes through the index when `tags` / `status` / `cursor` are given, plain calls keep the legacy shape | read-only |
| `asset_status` | Set status: `active` / `archived` / `trashed` | `STATUS <id> <status>` |
| `asset_tag` | Replace the tag list (controlled vocabulary, de-duplicated; an empty list clears) | `TAG <id> <comma-joined tags>`; clearing is `TAG <id>` |
| `asset_rename` | Rename (2–41 lowercase letters, digits, `-`, `_`) | `RENAME <id> <new_name>` |
| `asset_reindex` | Rebuild the index from the manifests on disk | `REINDEX` |

Write tools are manifest-first: `asset.json` is written before the index; confirmation strings are compared character by character, and a mismatch returns `confirmation_mismatch` without writing anything. Sorts: `updated_desc` (default), `updated_asc`, `name`, `created_desc`; `limit` 1–200, pass `next_cursor` back verbatim to page.

### 10.3 Tag vocabulary

Tags use a **controlled vocabulary** (v1, nine entries): `功能件` (functional parts), `灯具` (lamps), `收纳` (storage), `场景` (scenes), `机械` (mechanical), `无人机` (drones), `桌面` (desktop), `测试` (test), `旧版` (legacy). A tag outside the vocabulary is rejected outright (`invalid_argument`); extending it is a deliberate code change (`catalog_service.TAG_VOCABULARY`), never a runtime write — this keeps tags from sprawling so the sidebar filters stay useful.

### 10.4 Local web dashboard

```bash
print3d asset serve [--port 8765]                        # defaults to http://127.0.0.1:8765
print3d asset --workspace /path/to/ws serve --port 9000  # --workspace belongs to the asset level
```

- **Binds `127.0.0.1` only**: any other host is rejected outright; do not forward it to a LAN or the public internet.
- **Browsing plus write actions**: the page is primarily for browsing, and a model's detail drawer offers Export and Slice buttons. Export opens a format menu for STL, STEP or 3MF (`POST /api/export`, JSON `{"id": "<asset_id>", "format": "stl|step|3mf"}`, with `format` defaulting to `stl` when omitted): STL and STEP copy `model.stl` / `model.step` from the latest usable revision (when the revision has no `model.step`, STEP is disabled in the menu with a "no STEP" note and returns 404 via the API); 3MF is packaged on the server from that revision's verified STL into a standard 3MF (`unit="millimeter"`, with `[Content_Types].xml` and `_rels/.rels`, plus `Metadata/thumbnail.png` when a cached preview exists, using only stdlib ZIP/XML and no lxml dependency). Downloads carry `Content-Type` (`model/stl` / `model/step` / `model/3mf`), `Content-Disposition`, `X-Export-Revision` and `X-Export-Sha256`. Slice opens a parameter settings dialog backed by `GET /api/slice/options`, which returns ready local targets and defaults read from each target's resolved process/filament presets (`inherits` resolved); you can pick a target (showing bed size and slicer) and set material (PLA/PETG/ABS etc., which implies recommended nozzle/bed temperatures unless overridden), layer height, infill density, infill pattern, walls, top/bottom shells, nozzle/bed temperatures and build plate — every field left blank keeps the preset value, shown in the input placeholder, and PrusaSlicer targets display a note that JSON overrides are not applied. Submitting calls `POST /api/slice` with JSON `{"id": "<asset_id>", "target": "<optional>", "options": {...}}` (`target` defaults to the first ready target; `options` accepts only `SliceOptions` process/material keys, rejecting control keys such as `asset_id`, `target`, `printer` or `allow_open`, and validates types and ranges synchronously before submitting a job, returning 400 on invalid input). The page then polls `/api/job?id=<job_id>`; on success it switches to the Slices module and opens the new slice's detail, while failures show the reason (parameter errors keep the dialog open with your inputs intact). If no slicing target is ready, the asset has no usable STL or slicing fails, the buttons become clickable again and the reason is shown. Status, tags and names still change through the MCP tools' confirmation flow (§10.2); the dashboard's only writes are the five POST endpoints for export, slicing, sending a print and printer management (`/api/export`, `/api/slice`, `/api/send`, `/api/printer-save`, `/api/printer-remove`), which validate `Host`, same-origin `Origin` (local script calls without `Origin` are accepted) and `Content-Type: application/json`, cap the request body at 64 KiB and never change the model manifest, status or tags.
- **Printer management and send/reprint**: the top bar gains a Printers button opening a management dialog: it lists configured printers (protocol, model, address and an online-status badge) and supports adding, editing and removing. The form offers the Bambu LAN, Klipper (Moonraker), OctoPrint and PrusaLink protocols — the generic `http` adapter stays config.json-only; each protocol takes exactly one credential: Bambu LAN access code (a serial is required), Moonraker/OctoPrint API key or PrusaLink password. Credential values never return to the page — the list only shows the source (secrets.json file / environment / none); file credentials are merged atomically with 0600 permissions into `secrets.json` under `printers.<id>.<role>`, the `PRINT3D_PRINTER_<ID>_<ROLE>` environment variable wins and a file credential is refused when the credential resolves from the environment, and changing the address or re-adding after removal requires re-entering the credential whenever a file credential exists, so an old credential never follows a printer to a new address. The slice drawer gains a Print button opening a send dialog that picks a printer and shows each printer's status: a known-offline printer shows a "connect it before sending" notice (the server still preflights and refuses it), while an unknown or still-checking status does not block submitting; with no printer configured the dialog shows a notice and a jump into printer management (`POST /api/send` returns 400 in that case). The print-record drawer gains Reprint: the same G-code is sent again — the idempotency marker is skipped, but the per-printer lock, source-mesh checks and live printer-state preflight still apply. Sending calls `POST /api/send` (JSON `{"slice_id": "s_…", "printer_id": "…", "force": false}`, `true` for reprints) and reuses the full MCP `printer(action="send")` implementation; when the job reaches a terminal state the dashboard re-indexes and opens the new print record. For Bambu LAN printers the send is handed off through the Bambu Connect forwarding app (`gcode.3mf` + the official URL scheme): with Connect not installed, the printer list, the add form and the send dialog all say to install and log in first, and `POST /api/send` refuses with install guidance; a handed-off print record is labelled "handed off to Bambu Connect — awaiting the printer" in its drawer.
- Features: search, type tabs (models / references / slices / print records), status/tag filters, sorting, grid/list toggle, detail drawer (revision timeline + provenance + related records); the model drawer supports multi-format export or custom-parameter slicing whose result lands in the Slices module. Reference cards and the drawer show the original image, served read-only by `/thumb/<reference_id>` (only indexed, valid reference records; path traversal and mismatched IDs are refused). Slice cards and drawers show the source model's cached thumbnail, served read-only by `/thumb/<slice_id>`: it prefers the cached preview for the sliced `revision`, falls back to the source model's latest cached preview, and finally falls back to the glyph placeholder when no preview is cached (the dashboard never renders on request). Print record cards use a glyph placeholder, and their drawer shows key metadata, failure reasons and clickable related records. Model thumbnails read only cached previews for the asset's latest revision (`cache/previews/`, matching `print3d preview` default names, MCP `model_preview` hash-suffixed names and Blender render subdirectories, preferring `iso` and never falling back to older revisions). Only loopback `Host` headers (`127.0.0.1` or `localhost`) are accepted, blocking DNS rebinding; page, API and viewer responses send `Cache-Control: no-store`, while thumbnails send `no-cache`, so refreshing after a preview re-render shows the new thumbnail immediately.
- **Language switching and the Models menu**: the dashboard top bar offers a Chinese / English segmented toggle (client-side only: no page reload and no backend writes). It prefers the browser's `localStorage` (key `print3d.dashboard.lang`, gracefully falling back to in-memory state if storage is blocked); on a first visit without a saved choice it uses `navigator.language` — Chinese when it starts with `zh`, English otherwise. Switching language immediately translates the sidebar, status/tag filters, sort and view controls, card statuses and revision counts, the detail drawer (overview / revision timeline / provenance / related / error), the export format menu, the slice parameter dialog (already-typed parameter values and modal scroll position are preserved, and buttons for in-flight export/slice jobs return in the current language when finished), the printer management dialog (typed form inputs are preserved) and the send-to-printer dialog (the selected printer is preserved) and toast notices; multiple dashboard tabs on the same origin stay in sync via the browser `storage` event. The first item under Library is Models (模型), mapping to `type=model`, while All (全部) under Status still means all statuses. Model names, prompts, tag values (the controlled tag vocabulary itself is Chinese) and backend/slicer error `message`/`hint` and G-code fields are left verbatim rather than machine-translated. Switching language only changes presentation: every `/api/*` route and parameter is unchanged.
- Dashboard API: `/api/search` accepts `type=model|reference|slice|print` (default `model`) and the matching `status` filter; `/api/facets` returns per-type counts under `types` plus the `status` distribution for the chosen type; `/api/detail` returns `entity`, `provenance` and `related` (related summaries omit `path` and bulky build logs; model `entity.meta` also includes `export_formats` and `export_revision`). `GET /api/slice/options` (read-only, stale-while-revalidate: an expired payload is returned immediately while a single background thread rebuilds it, warmed up at startup) returns `targets` (with `ready`, `problems`, `overrides_supported` and `defaults`), `materials`, `infill_patterns` and `build_plates`. Invalid `type` or an unsupported `status` for that type returns 400 with the allowed values in the hint. Browsing endpoints serve GET/HEAD only; `POST /api/export`, `POST /api/slice`, `POST /api/send`, `POST /api/printer-save` and `POST /api/printer-remove` are the only write endpoints, and other write methods get 405; `GET /api/printers` returns configured printers with their credential sources (never the values) and `GET /api/printer-status?id=<printer_id>` returns one printer's live status (offline or unreachable degrades to `ok: false` with HTTP 200); `GET /api/job?id=<job_id>` returns a job's state and result (polling a slice or print job to a terminal state triggers a re-index).
- Rebuilds the index once on startup; re-indexes when polling sees a slice or print job reach a terminal state so the new slice or print record appears in its module immediately; Ctrl+C stops it (shutting down the dashboard's own slice worker pool).

P2 brings references, slices and print records into the index and dashboard; the model drawer supports STL / STEP (when present) / 3MF export and custom-parameter slicing (landing in the Slices module), and slice records display the source model's thumbnail. MCP tools, parameters and confirmation strings are unchanged, and the model write path is unchanged.

---

---

## 11. Configuration and secrets

### 11.1 Precedence

```text
CLI flags > environment variables > <workspace>/config.json > defaults
```

Common environment variables:

| Variable | Purpose |
| --- | --- |
| `PRINT3D_WORKSPACE` | Workspace path, defaults to `~/.print3d` |
| `PRINT3D_CONFIG` | Explicit `config.json` |
| `PRINT3D_TOKEN` | HTTP Bearer token |
| `TRIPO_API_KEY` / `HUNYUAN3D_API_KEY` / `OPENAI_API_KEY` | provider keys |

Provider key resolution order: the variable named by `api_key_env` → `PRINT3D_<ID>_API_KEY` → `<ID>_API_KEY` → `secrets.json`.

Printer credentials do not use that provider resolution and never fall back to `<ID>_API_KEY`: first `PRINT3D_PRINTER_<ID>_<ROLE>` (non-alphanumerics in the ID become `_`, then upper-case; ROLE is `API_KEY` / `ACCESS_CODE` / `PASSWORD`), then `printers.<id>.<role>` in `secrets.json`. The pre-0.8.0 `api_key_env`, `access_code_env` and `password_env` fields on printer objects are now ignored.

### 11.2 config.json structure

```json
{
  "server": {"host": "127.0.0.1", "port": 8765, "token_env": "PRINT3D_TOKEN"},
  "providers": {
    "cloud": {"tripo": {"adapter": "tripo", "api_key_env": "TRIPO_API_KEY"}},
    "local": {}
  },
  "images": {"openai": {"adapter": "openai", "api_key_env": "OPENAI_API_KEY"}},
  "cad": {"backend": "text2cad", "python": null, "sculta_path": null, "freecad_path": null, "timeout_s": 120, "engines": {}},
  "render": {"backend": "blender_cli", "blender_path": null, "timeout_s": 300},
  "targets": {},
  "printers": []
}
```

Secrets are **not written into config.json**. `print3d config` reports only `has_key`, and logs and tool output are redacted.

`server.payload_mode` defaults to `"compact"` (the same JSON without indentation); set `"full"` to keep the historical indented JSON. Tool results no longer also return a duplicate `structuredContent` block — parse the JSON in the text block. It only affects the text size returned to the Agent; the JSON fields are unchanged.

### 11.3 secrets.json

```json
{
  "providers": {
    "tripo": "tripo_api_key_here",
    "hunyuan": "hunyuan_api_key_here",
    "openai": "openai_api_key_here"
  },
  "server": {"token": "optional_http_bearer_token"},
  "printers": {"u1": {"api_key": "printer_api_key_here"}}
}
```

The `printers` block accepts `api_key`, `access_code` and `password`; keys are printer ids (lower-case).

```bash
# macOS / Linux
chmod 600 ~/.print3d/secrets.json
```

```powershell
# Windows: drop inheritance, keep only you, SYSTEM and Administrators
icacls "$env:USERPROFILE\.print3d\secrets.json" /inheritance:r /grant:r `
  "$($env:USERNAME):(F)" "*S-1-5-18:(F)" "*S-1-5-32-544:(F)"
```

macOS and Linux use mode bits; Windows uses the file ACL. On startup `print3d`
reads the DACL of `secrets.json` and, if a broad group (`Everyone`,
`Authenticated Users`, `Users`, `Guests`) can read it, raises the
`secrets_insecure` warning together with the `icacls` command above. It only
inspects the permissions — it never changes them.

**Where the workspace lives matters**: the default `%USERPROFILE%\.print3d`
inherits "you + SYSTEM + Administrators" from your profile, which is the
equivalent of `chmod 600`. On a data drive (`D:\`, `E:\` …) the inherited ACL is
often `Authenticated Users: Modify`, so any other local user could read
`secrets.json`. Either keep the workspace in your profile or tighten it with the
command above.

Keeping keys in environment variables is still preferable, especially on shared
machines and in CI.

### 11.4 Multiple instances

Use different `--workspace` / `PRINT3D_WORKSPACE` values to isolate assets, jobs and configuration. Do not share one workspace between two instances: job queues, slice directories and `config.json` will all trip over each other.

---

## 12. Security boundaries

1. **Read-only tools are free**: `capabilities`, `system_status`, `job_status`, `asset(action="list")`, `asset_list`, `asset_search`, `asset_detail`, `model_show`, `printability_check`, `design_rules`, `orientation_plan` need no confirmation and return `writes_performed: false`; `model_preview` only writes the preview cache.
2. **Writes require exact confirmation**: confirmation strings are compared character by character; a mismatch returns `confirmation_mismatch` and writes no files. Do not assemble `confirm` from memory — copy it from `slice(action="plan")` or a tool result.
3. **Path sandbox**: except for `image(action="import")` reading an image you specify, every user-supplied path is resolved (symlinks included) and validated; an escape returns `path_outside_workspace`. `asset(action="export")`'s `out_path` is confined to the export-only `exports/` directory, so it cannot overwrite workspace files such as `config.json` or `secrets.json`.
4. **Script policy + subprocess isolation**: build123d scripts pass an AST allowlist first, then run in a separate process group with CPU/file/handle limits, a timeout SIGKILL and a clean environment; sculta, FreeCAD and third-party `cad.engines` engines run with the same limits. bpy scripts are reviewed and then run the same way. Static review is defence in depth, not a multi-tenant sandbox. On Windows the child runs in a Job Object and a timeout kills the whole tree, but there are no CPU/file-size/handle limits — `capabilities.sandbox` is the authoritative answer.
5. **Bounded downloads**: cloud model downloads and concept-image URL downloads accept only http(s), limit the number of redirects, count bytes as they stream and re-check the target after every redirect (private and loopback addresses are refused by default; a provider may opt in with `providers.cloud.<id>.allow_private=true` or `images.<id>.allow_private=true`); HTTP mode compares Bearer tokens in constant time.
6. **No arbitrary G-code**: `send` accepts only slicer output, checks before uploading, and does not retry automatically. Flow-calibration G-code can only be written to `config.json` by an operator; the model can only switch an existing configuration on or off.
7. **Secrets never reach the logs**: read only from environment variables or `secrets.json`, with uniform redaction on output.
8. **Local by default**: apart from explicitly calling cloud generation, modelling, rendering and slicing all happen on your machine; sending goes only to your printer.

**It is not a service for untrusted users.** Do not expose HTTP mode to the public internet; on shared machines keep workspace and secrets permissions tight; cloud generation sends the prompt/image to a third party, so use the local path for sensitive content.

The `sandbox` field of `print3d capabilities` is exactly what this machine enforces for every modelling-engine subprocess (`wall_clock_timeout`, `tree_kill`, `kill_method`, `cpu_time_limit`, `file_size_limit`, `open_file_limit`). The last three are `false` on Windows — that is a fact about the platform, not a setting; if you need strict quotas, run model builds on macOS/Linux.

---

## 13. Troubleshooting

Every failed tool returns one envelope:

```json
{"ok": false, "error": {"code": "…", "message": "…", "hint": "…", "details": {}}}
```

**Read `error.hint` first** — it is usually the next step. Common error codes:

| code | Meaning | What to do |
| --- | --- | --- |
| `config_missing` | `config.json` not found | `print3d init`, or check `PRINT3D_WORKSPACE` / `--workspace` |
| `config_invalid` | Configuration JSON / field is invalid | `print3d config` to see the parse result, then fix the field per the hint |
| `secrets_insecure` | `secrets.json` permissions are too broad | macOS / Linux: `chmod 600 <workspace>/secrets.json`; Windows: `icacls <workspace>\secrets.json /inheritance:r /grant:r "%USERNAME%:(F)"` |
| `path_invalid` | Path has the wrong form | Use an absolute path or a path relative to the workspace |
| `path_outside_workspace` | Path escapes the workspace | Put the file inside the workspace, or use `image(action="import")` |
| `not_found` | Asset / revision / file does not exist | `asset(action="list")` / `model_show` first, to confirm the id and revision |
| `invalid_argument` | Argument missing or conflicting | Check `details`; a common case is `size_mm` and `max_dimension_mm` given together |
| `confirmation_mismatch` | Confirmation string does not match | Copy the exact string from `slice(action="plan")` or a result; mind spaces and case |
| `adapter_unknown` / `adapter_unavailable` | Adapter not registered / environment unavailable | `capabilities` to see what is available; check the Blender and Orca paths |
| `job_not_found` | Job id does not exist | `print3d job list` to see recent ids |
| `job_invalid_state` | Job state does not allow the operation | Wait for the job to finish, or submit it again |
| `internal_error` | Unexpected exception | Check the message and the host's MCP logs; reproduce geometry problems with `print3d cad run` |

### 13.1 Symptom → action

| Symptom | Check first |
| --- | --- |
| The host cannot see the tools | Whether the command is an absolute path, whether `args` contains `serve --stdio`, whether the host was restarted; run `print3d tools` by hand first |
| CAD unavailable in `capabilities` | Whether `.venv` has build123d installed; the interpreter reported by `print3d --version` and `capabilities.cad` |
| Script static review fails | Whether the first line is `from build123d import *`; whether a `_` attribute, `eval`/`open`/`getattr` is used; whether a module outside the allowlist is imported |
| Build fails with no visible reason | The build result has `stdout` / `stderr` / `exit_code`; reproduce in `/tmp` with `print3d cad run` first |
| `watertight: false` / `boundary_edges > 0` | An open shell or unmerged solids; check booleans, `fillet` and imported meshes. Read `degenerate_triangles` first: the verdict already excludes those zero-area faces, so `false` here is a real problem |
| `degenerate_triangles > 0` (with `watertight: true`) | Zero-area faces at fillet and chamfer seams; they do not affect printing and need no script change |
| `solids > 1` | Several non-touching solids; merge them with `union`, or split them into several assets |
| The model is not on the bed | Whether the bbox exceeds the target bed; whether the part's bottom face is at `z=0` |
| Cloud provider not ready | Whether the key is in an environment variable / `secrets.json`; the source reported by `capabilities.providers.cloud` |
| Cloud generation comes out the wrong size | Check `scale`; use `size_mm` or `max_dimension_mm` for an automatic fit |
| Local generation job fails | Whether the command is executable, whether the placeholders are right, whether `<outdir>/mesh.stl` was written; check the job's stderr |
| Slicing target not ready | Whether the preset paths exist, whether the slicer CLI is executable; the details from `slice(action="capabilities")` |
| Slicing times out | Raise `targets.<id>.timeout_s`; for complex models try a test slice with a coarser layer height / less support first |
| The slicer crashes | Switch to upstream OrcaSlicer; vendor-customised builds may not support the headless CLI; flatten the profile |
| The printer is unreachable | `printer(action="status")` to see the error; whether `base_url` is right, whether the machine is on the same subnet, firewall |
| `send` refuses: not idle | The printer is printing / paused / in error; clear the state on the screen first |
| `send` refuses: model mismatch | The printer's `model` and the target's `printer_model` must match |
| `send` refuses: material mismatch | Check the `slots` materials; pass `printer` + `slot` when slicing, or fix the slot configuration |
| HTTP 401 | `Authorization: Bearer`; whether the token matches `PRINT3D_TOKEN` / `secrets.server.token` |
| The viewer does not update | Regenerate it with `model_view(asset_id, confirm="VIEW <asset_id>")`; make sure you opened the asset-level `viewer.html` |
| A script reports a strange `ModuleNotFoundError` | Run it from a clean directory; the script's own directory goes on `sys.path` and can shadow standard library modules |

### 13.2 Logs and evidence

- `<workspace>/jobs/<job_id>/job.json`: job state, progress, result, errors;
- `<workspace>/slices/<slice_id>/`: `plate_1.gcode`, `slice.json`, optionally `statistics.json`;
- `<workspace>/assets/<asset_id>/vNNN/`: `model.py`, `model.stl`, `model.step`, `params.json`, reference;
- `<workspace>/logs/`: service logs (if configured).

When troubleshooting, keep the job and asset directories around; do not delete them in a hurry — they are reproducible evidence.

---

## 14. CLI quick reference

| Command | Purpose |
| --- | --- |
| `print3d init [--workspace DIR] [--force]` | Create the workspace and default configuration |
| `print3d capabilities` | Capability report (JSON) |
| `print3d engines [list\|install <name>]` | Show engine status; explicitly install/upgrade build123d or sculta |
| `print3d status` | System status (JSON) |
| `print3d config` | Effective configuration (secrets redacted) |
| `print3d tools [--tier core\|standard\|all]` | Registered MCP tools (JSON) |
| `print3d serve [--stdio \| --http] [--tier T] [--host H] [--port P]` | Start the MCP server |
| `print3d install-mcp [--client ID] [--write] [--remove]` | Dry-run / write client MCP config |
| `print3d bundle [--out FILE]` | Build a `.mcpb` archive |
| `print3d recipe list\|show\|render` | List/show/render built-in recipes |
| `print3d report <asset_id> [--revision V]` | Write a single-file acceptance report (`report.html`) |
| `print3d skill list\|show\|install` | Show/install the agent skill |
| `print3d job list` / `print3d job show <job_id>` | Inspect jobs |
| `print3d cad run <script.py> [--workdir DIR] [--timeout S] [--python PATH]` | Run a build123d script locally |
| `print3d image <prompt> --name NAME [--size 1024x1024] [--out PATH]` | Generate a concept image |
| `print3d preview <asset_id> [--revision v001] [--views iso,front] [--out PATH]` | Render the four views |
| `print3d view <asset_id> [--revision v001] [--open]` | Generate / open the interactive viewer |
| `print3d version` | Version |

Every subcommand accepts `--workspace` and `--config`; put them after the subcommand, for example:

```bash
print3d preview a_20261114T000000Z_abcdef12 --revision v001 --workspace /tmp/ws
```

---

## 15. Common recipes

### 15.1 Change one hole in an existing STEP

```text
asset_id = model_write(script_with_INPUT_STEP, name="bracket-v2", confirm="WRITE bracket-v2")
→ model_build(asset_id, input="/path/bracket.step", confirm="BUILD <asset_id>")
→ model_preview(asset_id)
→ asset(action="export", asset_id, artifact="step", confirm="EXPORT <asset_id>")
```

In the script, read the source file with `import_step(INPUT_STEP)` and export only the new revision; the original STEP is untouched.

### 15.2 Image-to-3D where dimensions must be exact

```text
generate(action="cloud", provider="tripo", image="/path/ref.png", name="shell",
               size_mm=[116, 101, 44], confirm="CLOUD shell")
→ job_status(job_id)
→ printability_check(asset_id, target="u1")
```

`size_mm` runs the same mesh fit automatically after download, landing directly in three-axis millimetres. Without three-axis data, scale proportionally with `max_dimension_mm`, then fine-tune with `mesh_fit`.

### 15.3 Reference modelling from an image

```text
image(action="import", path="/path/sketch.jpg", name="lamp-base", confirm="IMPORT lamp-base")
→ returns image_path (a workspace-relative path)
→ model_write(script, reference="<image_path>", confirm="WRITE lamp-base")
→ model_build → model_preview
```

The host model looks at the image; you supply the dimensions and the back-side structure in the prompt.

### 15.4 Dry run first, then send

```text
printability_check(asset_id, target="u1")
→ orientation_plan(asset_id, target="u1")
→ slice(action="plan", asset_id, "u1", options={"material": "PLA"})
→ slice(action="run", ..., confirm="SLICE <asset_id> u1")
→ slice(action="inspect", slice_id)
→ printer(action="status", "u1")
→ send(slice_id, printer_id="u1", confirm="PRINT u1 <slice_id>", start=false)   # upload only
→ send(slice_id, printer_id="u1", confirm="PRINT u1 <slice_id>", start=true)    # start after confirmation
```

### 15.5 Slice only, no printing

```text
slice(action="run", ...)
→ slice(action="inspect", slice_id)       # get slices/<slice_id>/plate_1.gcode
```

The G-code stays in the workspace; you can copy it out yourself or have the slicer review it. Print3D does not offer arbitrary G-code upload — it sends only output it sliced itself.

---

## 16. Upgrade, backup and uninstall

### 16.1 Upgrade

PyPI / `uv tool` install:

```bash
uv tool upgrade print3d
```

To move to an exact version, reinstall over the old one:

```bash
uv tool install print3d==<new-version> --force
```

With `uvx`, change `--from print3d==<version>` in the host config to the new version, then restart the host.

Source install:

```bash
cd Print3D
git pull
uv sync --extra dev --extra cad
uv run python -m pytest -q
```

Restart the host so that it relaunches `print3d serve --stdio`. After upgrading, check `print3d version` and `capabilities()` to confirm the version and capabilities.

### 16.2 Backup

What needs backing up:

- `<workspace>/assets/`: models, scripts, STEP, references, viewers;
- `<workspace>/config.json`: targets / printers configuration;
- `<workspace>/secrets.json`: keys (store them encrypted separately; never commit them to git);
- `<workspace>/profiles/`: custom slicing presets.

`cache/` and `jobs/` can be rebuilt or discarded; keep the G-code under `slices/` as needed.

### 16.3 Uninstall

```bash
# PyPI / uv tool install
uv tool uninstall print3d

# source install: delete the repo and virtualenv
rm -rf /path/to/Print3D

# workspace (delete only after confirming you no longer need the assets)
rm -rf ~/.print3d
```

`uvx` installs nothing globally, so usually only the host entry needs removing; clear its cache with `uv cache clean print3d` if needed.

If a key has ever been in a shared environment or a log, **rotate** it in the provider console; deleting the file is not remediation.

---

## 17. More documentation

- [README](../README.en.md) — project overview, features, 0.4.2 updates, 0.3.0/0.2.0 history and acknowledgements
- [NOTICE](../NOTICE) — reference-project attribution, copyright and full MIT license text
- [Manual (中文)](MANUAL.md) — the Chinese version of this manual

---

## 18. Agent integration

> This chapter covers the agent integration added in 0.4.2. Versions 0.3.0 and earlier do not have these commands.

### 18.1 MCP resources

Resources are read-only JSON snapshots, useful before calling tools:

| URI | Content |
| --- | --- |
| `print3d://printers` | configured printers, adapters, toolheads and slots; no network probe |
| `print3d://assets` | the 20 most recent assets and their latest revision (read on demand, to keep the context small) |
| `print3d://assets/{asset_id}` | one asset manifest, revisions, spec and viewer path |
| `print3d://jobs/{job_id}` | one async job's state, progress and result |
| `print3d://capabilities` | the same report as the `capabilities` tool |

Resources never contain API keys. Ids are validated; an unknown id returns an MCP error rather than an empty object.

### 18.2 Prompts

Four prompts encode the workflow for the host:

- `design_part(description, dimensions, material, printer)`: requirement → `model_write → model_build → model_measure → model_validate → slice(action="plan")`.
- `review_print(asset_id, revision, target)`: inspect spec and measurements before slicing.
- `repair_print(asset_id, issue)`: turn a failure into one measurable change.
- `choose_recipe(requirement)`: choose among bracket / spacer / enclosure / adapter_bushing / calibration (build123d) and knob / cable_clip / rounded_tray (Blender).

Prompts are text; they do not call tools for the agent. The hard limits remain in tool arguments and confirm strings.

### 18.3 Tool tiers

```bash
print3d tools --tier core
print3d serve --stdio --tier core
```

- `core` (14 tools): model, measure, printability, slice dry-run/run, printer status and `send` — the short "make one part" loop.
- `standard` (31 tools): core plus assets, asset search and detail (`asset_list`, `asset_search`, `asset_detail`), previews, drawings, assembly, splitting, diff, likeness, recipes, route decisions (`route`), slice inspection and printer setup.
- `all` (41 tools): the full surface (default), including `generate`, `mesh_fit`, the four 3MF mesh tools and asset management tools (`asset_reindex`, `asset_rename`, `asset_status`, `asset_tag`).

These are the 1.1.0 (main branch) counts: 14 / 31 / 41; the 0.9.1 release has 14 / 28 / 34.

Precedence: `--tier` > `PRINT3D_TOOL_TIER` > `config.server.tool_tier` > `all`. Filtered tools do not appear in `list_tools`; calls fail as unknown tools. Pre-0.4.0 names are not registered at all since 0.5.0.

### 18.4 Client setup (install-mcp)

```bash
print3d install-mcp                                # dry run: show paths
print3d install-mcp --client cursor --write        # merge one client
print3d install-mcp --client cursor --remove       # dry-run removal
print3d install-mcp --client cursor --remove --write
print3d install-mcp --client claude-desktop --path /tmp/claude.json --write

# Codex writes ~/.codex/config.toml, only [mcp_servers.print3d]
print3d install-mcp --client codex --write
```

Supported: `claude-desktop`, `cursor`, `gemini`, `windsurf`, `claude-code`, `codex`. A `*.print3d-backup-<UTC>` file is written first; only the `mcpServers.print3d` (Codex: `[mcp_servers.print3d]` in TOML) entry is merged. A different existing entry is refused unless `--force` is passed.

The entry uses the resolved `print3d` executable and `serve --stdio`. If the host cannot find Python/uvx, fix the command as in §2.1.

### 18.5 `.mcpb` and Docker

```bash
print3d bundle --out dist/print3d.mcpb
```

The `.mcpb` is a zip with `manifest.json`, `pyproject.toml` and `src/` (including the skill), without tests or caches. The manifest declares a Python entry point and `PYTHONPATH`; it is **not** a self-contained interpreter, so the host still needs Python 3.11+ and the dependencies.

```bash
docker build -t print3d .
docker run -i --rm -v print3d-data:/data print3d
```

The image is `python:3.12-slim` with `.[cad]`, runs as uid 10001 (non-root), and keeps the workspace at `/data`. It contains **no** slicer, Blender or printer network access; real slicing runs on the host or in a derived image.

### 18.6 Recipes and skill

```bash
print3d recipe list
print3d recipe show bracket
print3d recipe render bracket --params '{"length": 80, "hole_d": 4}'
print3d skill install print3d-design --dest ~/.dsh/skills
print3d skill install print3d-blender --dest ~/.dsh/skills
```

`recipe render` returns a script, a spec v2 and static checks; it does not write an asset. The result names its `engine`: a `cad` script goes to `model_write`, a `blender` script goes to `blender_scene(action="build")`, and only then does a revision exist. Unknown, negative or geometrically impossible parameters are rejected. The skill is instructions for the agent, not executable code.

### 18.7 PrusaSlicer and Bambu Studio

Set the target's `slicer` field:

```json
{
  "targets": {
    "mk4": {
      "printer_model": "Prusa MK4",
      "slicer": "prusaslicer",
      "slicer_path": "/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
      "machine": "/absolute/path/to/machine.ini",
      "process": "/absolute/path/to/process.ini",
      "filament": "/absolute/path/to/filament.ini"
    },
    "bambu": {
      "printer_model": "Bambu Lab P1S",
      "slicer": "bambustudio",
      "slicer_path": "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
      "machine": "/absolute/path/to/machine.json",
      "process": "/absolute/path/to/process.json",
      "filament": "/absolute/path/to/filament.json"
    }
  }
}
```

- `prusaslicer`: `--load` for each `.ini`, then `--export-gcode --output`. JSON process/material overrides do not apply and are reported as a warning. Use a complete PrusaSlicer-exported `.ini`; the CLI `--printer-profile` flag is unreliable, so the bed comes from the `.ini` `bed_shape` and `slice(action="plan")` reports it as `bed_mm`.
- `bambustudio`: Orca-compatible `--load-settings/--load-filaments/--slice`; profiles stay JSON.
- `orca`: unchanged.
- `slice(action="capabilities")` resolves the binary per target, probes `--help` and checks profiles. A missing binary makes `ready: false`; it never silently falls back to Orca.
