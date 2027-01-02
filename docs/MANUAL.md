# Print3D 使用手册

[中文](MANUAL.md) · [English](MANUAL.en.md)

> **当前版本 1.1.0（2027-01-03 已发布）。** 上一版本为 1.0.1（2026-12-30）；下文安装命令按 1.1.0 编写。核心包不再强制安装 CAD 依赖。

> 这是一份面向使用者的操作手册：从安装、接入 MCP 宿主，到建模、预览、切片、上机，以及出错时先查哪里。
>
> - 想先了解项目全貌：看 [README](../README.md) 的「1.1.0 资产平台 P2：参考图、切片与打印记录（已发布）」「1.0.1 看板缩略图修复」「1.0.0 资产平台与稳定性强化」与「功能」。
> - 只想尽快跑起来：用 §1.2 的 Agent 安装提示词，或按 §1.3 手动安装。
> - 需要全部切片参数与打印机字段：见 §8、§9；排错见 §13。
> - 想找回以前做过的模型，或想要一个看板：见 §10 资产平台。
> - 1.1.0（2027-01-03 已发布）：资产平台 P2——参考图、切片与打印记录进入同一 SQLite 索引与本地看板；支持按类型/状态筛选、跨记录关联跳转、参考图原图查看与中英文切换；模型抽屉支持多格式导出（STL / STEP / 3MF）与自定义参数切片（完成后进入切片模块）；看板支持打印机管理、发送打印与重新打印，Bambu LAN 经 Bambu Connect 移交完整切片工程 `gcode.3mf`（A1 真机全链验证通过）；未指定床温默认 65 °C，修复 Bambu Studio `include` 模板导致动态流量校准/热床调平不生效，`/api/slice/options` 改为 stale-while-revalidate；FreeCAD worker 阻止向签名 `.app` 写 `.pyc`。MCP 工具、参数与确认串不变（仍为 core 14 / standard 31 / all 41）；索引 schema 升到 v3 并自动迁移重建。详见 README「1.1.0 资产平台 P2：参考图、切片与打印记录（已发布）」。
> - 1.0.1（2026-12-30 已发布）：修复资产平台看板真实缩略图不加载的问题（`hidden` 与 `loading="lazy"` 冲突），有预览直接显示、加载完成后淡入，无图仍回退占位图形；README 顶部新增资产平台看板与主战坦克分件爆炸图。无工具面、schema 或数据格式变更；Bambu Connect 交接不在本版。详见 README「1.0.1 看板缩略图修复（已发布）」。
> - 1.0.0（2026-12-30 已发布）：新增资产平台（7 个 `asset_*` 工具、SQLite FTS5 中英文检索、状态与受控标签、出处时间线、只读 Web 看板），tier 分布变为 14 / 31 / 41；修复迁移并发、检索、Web 安全与工具注解问题，并更新文档计数。详见 README「1.0.0 资产平台与稳定性强化（已发布）」。
> - 0.9.1（2026-12-22 已发布，引擎闭环、按需上下文与 3MF 网格编辑）：`route` 的 `next.arguments` 自动给出推荐引擎，`model_write` 对新资产采用 route 推荐且已安装的引擎；`core` 增到 14 个工具；instructions 按 tier 生成并精简；新增 `mesh_inspect`/`mesh_compare`/`mesh_hole_resize`/`mesh_repair` 四个 3MF 工具（`all`），新增 `networkx` 依赖。详见 README「0.9.1 引擎闭环、按需上下文与 3MF 网格编辑（已发布）」。
> - 0.9.0（2026-12-22 已发布，安全、引擎与完整性审查修订）：修复 20 项安全、引擎与数据完整性问题；工具数与确认串不变；默认紧凑 JSON 且不再返回重复的 `structuredContent`。详见 README「0.9.0 安全、引擎与完整性审查修订（已发布）」。
> - 0.5.2（已发布，Windows 回归通过）：锁内字段级合并打印机、Windows 锁冲突识别、失败重建清空产物映射（2026-12-22 修订后，已成功版本在重建失败时保留上次成功产物）、任务先租约后写 `job.json`、启动恢复只在服务器启动时执行。
> - 0.5.0（已发布）：`config.json` 跨进程锁、`send` 对 `allow_open` 切片二次检查、bridge token 目录 `0700`、旧工具名（19 个）已从 MCP 面移除、不可调用、G-code 解析拆到 `print3d/gcode.py`。
> - 0.4.3（已通过 Windows 回归）修复失败构建遮蔽上一版、未知打印机状态可发送、跨源重定向泄露密钥、负数切片参数被静默忽略、`printer_save` 更新丢字段，并把 OCC `is_valid` 纳入证据判决；详见 README「0.4.3 修复」。
> - 0.4.2（2026-12-07 发布）新增 MCP resources / prompts、工具分层、客户端自动配置、配方/技能包、PrusaSlicer / Bambu Studio 适配，以及 `model_fit` 配合检查与 `model_report` 验收报告；0.3.0 的 spec v2 特征、`model_measure` / `model_diff`、`doctor` 与 `send` 安全仍是基础。详见 §18、§6.2 与 README 的「0.4.2 更新」。
>
> 文中命令统一写 `print3d`：
>
> - 已用 `uv tool install "print3d==1.1.0"` 安装：直接运行；
> - 只想临时运行：用 `uvx --python 3.11 --from "print3d==1.1.0" print3d ...`；
> - 从源码开发：在仓库根目录把 `print3d` 换成 `uv run print3d`。
>
> 只有源码安装需要在仓库根目录执行；PyPI 安装可以在任意目录运行。

## 目录

1. [安装与初始化](#1-安装与初始化)
2. [接入 MCP 宿主](#2-接入-mcp-宿主)
3. [第一个零件](#3-第一个零件)
4. [资产、版本与任务](#4-资产版本与任务)
5. [建模路径怎么选](#5-建模路径怎么选)
6. [预览、工程图与导出](#6-预览工程图与导出)
7. [可打印性检查与摆放](#7-可打印性检查与摆放)
8. [切片](#8-切片)
9. [打印机与上机](#9-打印机与上机)
10. [资产平台（Asset Hub）](#10-资产平台asset-hub)
11. [配置与密钥](#11-配置与密钥)
12. [安全边界](#12-安全边界)
13. [故障排查](#13-故障排查)
14. [命令行速查](#14-命令行速查)
15. [常见任务配方](#15-常见任务配方)
16. [升级、备份与卸载](#16-升级备份与卸载)
17. [更多文档](#17-更多文档)
18. [Agent 集成与 P2 能力](#18-agent-集成与-p2-能力)

---

## 1. 安装与初始化

### 1.1 需要什么

| 项目 | 要求 | 说明 |
| --- | --- | --- |
| Python | 3.11+ | 3.11 / 3.12 / 3.13 都可用 |
| 系统 | macOS / Linux / Windows 10–11 x64 | Windows 的子进程隔离是 Job Object + 墙钟超时，没有 POSIX `rlimit`；详见 §12 |
| [uv](https://docs.astral.sh/uv/) | 推荐 | 也可以用自己的 venv + `pip` |
| 磁盘 | 安装后核心约 70 MB；加 build123d/OCP 约 250 MB | 磁盘占用估算，不是网络下载量；建模引擎按需安装（`print3d engines install build123d`） |
| Blender（可选） | 4.2+ | `blender_scene`、`mesh_fit`、`model_preview(quality="render")` 需要 |
| OrcaSlicer（可选） | 2.x | `slice_*` 需要；用你已安装的 CLI |

**不需要任何 API key**，也能完成参数化建模、预览、可打印性检查和导出。key 只影响概念图、云端生成等可选路径。

### 1.2 交给 Agent 安装（推荐新手）

不用自己逐条敲命令。复制下面这段（GitHub 代码块右上角有复制按钮）交给能执行命令的 Agent：

```text
你是我的安装助手。请在这台 macOS / Linux / Windows 机器上安装 Print3D MCP 服务：

仓库：https://github.com/ThinkArtWork/Print3D
依赖：Python 3.11+、uv；源码安装另需 git。

1. 检查系统和依赖；缺 uv 就按官方方式安装；Python 版本不够就告诉我，不要擅自改系统 Python。
2. 运行 uvx --python 3.11 --from "print3d==1.1.0" print3d init。不要加 [cad]，核心包不含 CAD 依赖。
3. 运行 print3d doctor 和 print3d capabilities（源码安装用 uv run），报告建模引擎、渲染、切片器、打印机状态。
4. 检查 OrcaSlicer 和 Blender 是否安装；缺失只报告，不要自动下载大文件。
5. 根据我的 Agent（DSH / Claude Desktop / Codex / WorkBuddy / Trae）生成 stdio 配置，优先用 uvx；如果 GUI 找不到 uvx，用 command -v uvx 的绝对路径。写入前先给我确认。
6. 先不要安装建模引擎。等我需要参数化建模时，再运行 uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d。
7. 不要索要 API key，核心功能不需要。最后给我一条测试提示词。
```

### 1.3 从 PyPI 安装（推荐）

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。不需要 clone 仓库。

临时运行，不污染全局环境：

```bash
uvx --python 3.11 --from "print3d==1.1.0" print3d init
uvx --python 3.11 --from "print3d==1.1.0" print3d capabilities
```

核心包不再强制安装 CAD 依赖：首次只下载 Python 3.11（本机没有时）与核心依赖。参数化建模和 STEP 特征测量需要建模引擎，到用的时候再装：

```bash
uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d
```

这条命令会把 build123d/OCP（约 250 MB）装进同一个 uvx 环境；`print3d engines` 查看全部引擎状态，FreeCAD 需自行安装，Sculta 用 `print3d engines install sculta`。想一步装好 CAD，把 `print3d==1.1.0` 换成 `print3d[cad]==1.1.0`。注意 `uvx` 环境是临时的：缓存被清理或规格变化后，装进该环境的引擎不会保留。需要经常使用时，改成持久安装：

```bash
uv tool install "print3d==1.1.0"
print3d init
print3d capabilities
print3d engines install build123d   # 需要参数化建模时
```

`uv tool install` 会把 `print3d` 放进 `~/.local/bin`。从 GUI 启动的 Agent 可能没有这个目录在 PATH 上，配置时要写 `command -v print3d` 的绝对路径（Windows 用 `print3d.exe`）。

#### 从源码安装（开发）

```bash
git clone https://github.com/ThinkArtWork/Print3D.git
cd Print3D
uv sync --extra dev --extra cad
uv run print3d init
```

Windows 用同一套命令，入口换成 `.venv\Scripts\`（PowerShell）：

```powershell
git clone https://github.com/ThinkArtWork/Print3D.git
cd Print3D
uv sync --extra dev --extra cad
.\.venv\Scripts\print3d.exe init
```

`uv sync --extra dev --extra cad` 会创建 `.venv` 并装上开发依赖与参数化建模依赖（build123d/OCP，约 250 MB）。只做切片/打印可以去掉 `--extra cad`，之后需要建模时运行 `uv run print3d engines install build123d`。

```bash
uv run ruff check src
```

> Windows 上如果 `OrcaSlicer` 的 `--help` 没有输出，不影响切片：Print3D 只在 `--help` 有内容时才据此判断 CLI 能力，静默时按“待验证”处理并继续。<br>
> Windows 需要 64 位 Python；`cadquery-ocp-novtk` 没有 win_arm64 wheel，Windows on ARM 目前不行。

源码安装只用于开发。普通用户优先用上面的 `uvx` 或 `uv tool install`。

### 1.4 初始化工作区

```bash
print3d init
print3d capabilities
```

默认工作区是 `~/.print3d`。`init` 创建目录骨架和 `config.json`，**不写任何密钥**，也不会覆盖已有配置；确实要重写时加 `--force`。

```bash
# 多实例 / 测试：换一个工作区
print3d init --workspace /path/to/print3d-workspace

# 或者用环境变量
export PRINT3D_WORKSPACE=/path/to/print3d-workspace
```

工作区里会出现：

```text
<workspace>/
  assets/         # 每个资产一个目录，版本在 v001/、v002/…
  cache/          # 预览图等可重建缓存
  config.json     # 非敏感配置
  exports/        # asset(action="export") 的默认落点（首次导出时创建）
  jobs/           # 后台任务记录 job.json
  logs/
  profiles/       # 切片 profile（如你的 U1 预设）
  references/     # 生成的概念图
  secrets.json    # 可选；只有你自己可读（见 §11.3）
  slices/         # 切片产物 plate_1.gcode、statistics.json
```

`print3d config` 打印合并后的生效配置，密钥永远只显示「有没有」，不显示值。配置优先级是：

```text
命令行参数 > 环境变量 > <workspace>/config.json > 内置默认值
```

---

## 2. 接入 MCP 宿主

Print3D 是一个标准 MCP server，本身没有 UI。宿主（DSH、Claude Desktop、Codex、Cursor 等）拉起它，然后由宿主的模型调用工具。

### 2.1 stdio（最常用）

在宿主的 MCP 配置里加一条：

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

三个容易踩的点：

- **`command` 必须能被宿主找到**：放在 PATH 上，或写绝对路径；宿主不会替你 `cd`，也不会展开 `~`。macOS 上 `uvx` 通常在 `~/.local/bin`，从 GUI 启动的宿主可能没有这个 PATH，这时用 `command -v uvx` 的结果。Windows 用 `uvx.exe` 的绝对路径，JSON 里反斜杠要写成 `\\`。
- **首次启动会下载 Python 与核心依赖**（不再强制下载 build123d/OCP），耗时取决于网络与包镜像，可能超过宿主默认超时；需要建模时用同一个 `--from` 规格运行 `uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d`，引擎会装进宿主实际使用的 uvx 环境——该环境是临时的，缓存被清理后需要重装。也可以先 `uv tool install "print3d==1.1.0"` 预热，再把 `command` 改成 `print3d`，`args` 改成 `["serve", "--stdio"]`，引擎也用 `print3d engines install build123d` 装进同一个持久环境。
- 如果希望工作区跟着项目走，把 `PRINT3D_WORKSPACE` 指到项目的 `.print3d`；否则默认用 `~/.print3d`（Windows 是 `%USERPROFILE%\.print3d`）。

### 2.2 DSH

首发提供 DSH bundle `print3d-mcp`（源码在仓库的 `packages/print3d-mcp/`）。在 DSH 的 Plugins / 扩展页安装后，它会注册一个名为 `print3d` 的 stdio MCP server；bundle 只写 MCP 配置，不安装 Python，所以本机仍需有 `uvx`。

也可以从命令行安装：

```bash
dsh plugin add print3d-mcp
# 或直接从仓库子目录安装
dsh plugin add github:ThinkArtWork/Print3D#path:/packages/print3d-mcp
```

安装前先确认 DSH GUI 能找到 `uvx`；如果找不到，在 bundle 的配置里把 `command` 改成绝对路径。旧版 `@local/print3d-mcp`（source 指向仓库 `dsh-print3d-mcp/`）如果显示 `missing`，先移除再装新包，不要让两个条目并存。

不使用 bundle 时，也可以在 DSH 的 `Settings → MCP` 里新增 stdio 服务器，配置同 §2.1。若当前 DSH 版本没有 MCP 设置页，再手动改 profile 的 `cordis.patch.yml`，条目 `id` 用 `mcp-manager`，改完重启 DSH；这是兜底方式，不要让安装器直接改 profile。

### 2.3 streamable HTTP

```bash
# 只监听本机
print3d serve --http

# 从别的机器访问：必须先设置 token
export PRINT3D_TOKEN="$(openssl rand -hex 32)"
print3d serve --http --host 0.0.0.0 --port 8765
```

默认地址是 `http://127.0.0.1:8765/mcp`。规则：

- 绑定非回环地址时，**没有 token 会直接拒绝启动**；
- 客户端用 `Authorization: Bearer <token>`；
- 不要把端口暴露到公网。需要跨机访问时，放在 Tailscale / SSH 隧道 / 反向代理后面。

### 2.4 验证连接

接入后先让宿主调用这两个只读工具：

```text
capabilities()      # CAD / 渲染 / 切片 / provider / 打印机是否就绪
system_status()     # 版本、工作区、任务计数；writes_performed: false
```

`capabilities` 里重点看：

- `cad.available: true`：build123d 可用；
- `engines[]`：已注册的建模引擎 —— `name`、`available`、`default`、`parametric`、`outputs`；`name` 就是 `model_write(..., engine=...)` 的可选值，默认是 `build123d`；
- `providers.cloud[].ready`：云端生成是否配置了 key；`views` 是该 provider 支持的多视图视角（空表示不支持多视图）；
- `targets`：切片目标是否解析到预设；
- `printers`：打印机是否配置。

---

## 3. 第一个零件

给宿主一句足够具体的话，例如：

> 做一个 120 × 80 × 22 mm 的三格收纳盘，壁厚 2.4 mm，底厚 3 mm，四角 R8，输出 STL 和 STEP。

宿主通常会走这条链：

```text
capabilities() → model_write(script, confirm="WRITE <name>")
→ model_build(asset_id, confirm="BUILD <asset_id>")
→ model_preview(asset_id) → printability_check(asset_id, target="u1")
→ slice(action="plan", asset_id, "u1") → slice(action="run", ..., confirm="SLICE <asset_id> u1")
→ printer(action="status", "u1") → send(..., confirm="PRINT u1 <slice_id>")
```

你不需要记住每一步，但需要知道每一步在做什么，尤其是 `confirm`：

- `model_write` 只保存脚本（和参考图），不执行几何；
- `model_build` 在子进程里执行，返回真实几何检查；
- `model_preview` 只写预览缓存，不改资产；
- `slice(action="plan")` 是 dry-run，不写文件；
- `send` 是唯一会真正让打印机动起来的工具，默认上传后立即开始。

### 3.1 一个最小脚本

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

这个脚本会得到一个 40 × 40 × 10 mm、中心 8 mm 通孔的方块。`model_build` 会返回类似：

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

判读顺序（都在 `checks` 里）：

1. `solids == 1`：一个实体，不是散件；
2. `watertight == true` 且 `boundary_edges == 0`：封闭；
3. `bbox_mm` / `volume_cm3`：尺寸和体量是否符合预期；
4. `nonmanifold_edges == 0`：没有非流形边。

`degenerate_triangles` 是零面积三角形（三个顶点重合）的数量，圆角/倒角接缝处常见，不影响打印，也不参与上面的判定——它只是把这件事如实报出来。所以**看到它非 0 不用改脚本**，只要 `watertight` 是 `true` 就是封闭的。

任何一项不对，先改脚本再切片，不要在切片器里赌。

### 3.2 没有宿主时用 CLI

想快速验证脚本，可以绕过资产库直接跑：

```bash
print3d cad run model.py --workdir /tmp/print3d-build
```

它会在 `/tmp/print3d-build` 写出 `model.stl` / `model.step`，并打印同样的 `checks`。适合调几何，不会创建资产，也不会出现在 `asset(action="list")` 里。

---

## 4. 资产、版本与任务

### 4.1 常用标识

| ID | 形态 | 来源 | 用途 |
| --- | --- | --- | --- |
| `asset_id` | `a_…` | `model_write` / `blender_scene` / `generate_*` / `mesh_fit` | 一个模型资产 |
| `revision` | `v001`、`v002`… | 每次 `model_write` 追加 | 资产的一个快照 |
| `job_id` | `j_…` | 云端生成、本地生成、切片、发送 | 后台任务 |
| `slice_id` | `s_…` | `slice(action="run")` | 一次切片产物 |

`asset(action="list")` 看资产和最新版本；`model_show(asset_id, revision=...)` 查看指定版本的信息（脚本默认省略，传 `include_script=True` 才返回；`history_limit=N` 只保留最新 N 个版本，`include_params=False` 省略 params 块），并在 `revisions` 里列出每版的 prompt、参考图、几何检查、图纸和 viewer。

### 4.2 版本怎么产生

- 第一次 `model_write(script, name="parts-tray", confirm="WRITE parts-tray")` 创建资产和 `v001`；
- 传 `asset_id` 再写一次，得到 `v002`，旧版本原样保留；
- `model_build` 只构建指定版本，不创建新版本；
- 想回到旧版本：`model_show(..., include_script=True)` 读出旧脚本，再 `model_write` 成一个新版本（保留历史），或直接用 `model_view(..., revision="v001")` 查看旧几何。

同一个资产不要混用建模后端：`model_write` 默认创建 `build123d` 资产（传 `engine=` 可选别的建模引擎，见 5.7；一个资产固定用一个引擎），`blender_scene` 建的是 `blender` 资产，`generate_*` 建的是 `cloud` / `local` 资产。混用会报类型错误。

### 4.3 异步任务

云端生成、本地生成、切片、发送都是后台任务：

```text
generate(action="cloud", ...) / generate(action="local", ...) / slice(action="run", ...) / send(...)
  → 立即返回 job_id
  → job_status(job_id) 轮询，或 CLI：print3d job show <job_id>
  → success 后拿 result（asset_id / slice_id / 上传结果）
```

`job_status` 返回 `state`、`progress`、`message`、`result` 和错误。`view="summary"` 省略 result/params/artifacts，只回报它们的字符数/数量；`include_result=False` 只省略 result。任务失败时不要只看 `state`，`error.message` 和 `error.hint` 通常已经说明下一步。

---

## 5. 建模路径怎么选

| 你的输入 | 推荐路径 | 入口 | 产物 |
| --- | --- | --- | --- |
| 图片 / 提示词，还不知道该走哪条 | 先判断路线 | `route` | 推荐路径 + 理由 + 可回传的 `record` |
| 文字描述 + 明确尺寸 | build123d 参数化脚本 | `model_write` → `model_build` | STL + STEP + viewer |
| 文字描述，先要概念图 | 概念图 + build123d | `image(action="generate")` → `model_write(reference=…)` | 同上，带概念图 reference |
| 草图 / 照片 / 已有概念图 | 参考图 + build123d | `image(action="import")` → `model_write(reference=…)` | 同上，带 reference |
| 有机形状、复杂倒角、阵列 | Blender bpy 脚本 | `blender_scene` | STL + GLB + Cycles 四视图 + `.blend` + viewer |
| 已有网格（STL/GLB/OBJ），要真实尺寸 | 网格校准 | `mesh_fit` | 校准后的 STL + GLB |
| 已有 STEP，要改一个特征 | STEP 输入 + build123d | `model_write` → `model_build(input=…)` | 新版本 STL + STEP |
| 本机已有生成模型 | 本地命令适配器 | `generate(action="local")` | STL 资产 |
| 愿意调用云端 API | Tripo AI / 腾讯混元 3D | `generate(action="cloud")` | STL 资产（可自动定尺寸） |

`route` 是这一节的入口：写任何几何之前先调用它，它返回推荐路径、理由、本机不可用的备选与缺口、是否该先问用户，以及下一步调哪个工具。判据不是“复杂程度”，而是两条：**形状能否拆成“基体 + 命名特征”**，以及**验收是量尺寸还是看像不像**。把返回的 `record` 作为 `route=` 传给 `model_write` / `blender_scene`，revision 就带上这个决定；之后 `model_build` 会给出 `route_check`——几何与决定不一致时提醒（只提醒，不拦截）。如果请求要的是“像”，而本机没有任何可跑的有机路线，`route` 会返回 `fallback: true`：它列出 `unblock` 里缺的东西（装 Blender、配 Tripo/混元 key、放宽 tier），只在用户接受近似时才走参数化。这类 revision 每次构建都会报 `fallback_taken`，不会把近似当成已满足的决定。

**文字加图片时，图片只承担“像不像”，文字承担验收条件。** 同一请求里既有描述又有参考图时，`route(acceptance=..., reference="image")` 会把两者分开：文字说清装什么、多大、受什么力，图片说明外观；`acceptance="both"` 时推荐 hybrid——功能体用参数化保证尺寸，有机外形用 Blender/生成模型，接缝用 `model_assembly` 检查。只给图片、没有说验收时，`route` 会先问“要外形像，还是要能装/能配”：前者走 mesh/Blender，后者必须量出关键尺寸再走参数化。照片默认就是 likeness 证据，不能拿它当尺寸来源；要尺寸就补测量或在 `route` 里明确说。

**文字需求有两条完整路径，走哪条由 `route` 判断，而不是默认进入 build123d**：一条是尺寸、结构明确时直接 `model_write` 参数化；另一条是先 `image(action="generate")` 出概念图，再把图片作为 `reference` 建模，适合先定造型方向。手头已有草图/照片时用 `image(action="import")`。图片不是前置条件，但确实是可选的一类输入。

经验原则：**尺寸优先用 build123d，形状优先用 Blender/生成模型，生成模型必须 `mesh_fit` 或 `size_mm` 落到毫米。** 拿不准就先 `route`，不要靠“看起来复杂”猜。同一条路线连续两个 revision 卡在同一个检查上，或 spec 里根本没有可验的尺寸时，应该重新 `route` 换路线，而不是继续改脚本。

### 5.1 build123d：文字 → 参数化模型

本节用默认的建模引擎 `build123d`（不写 `engine=`）；引擎相关见 5.7。

脚本契约（`model_build` 会先做静态检查）：

1. 第一行必须是 `from build123d import *`；
2. 定义 `def build_part()`，返回**一个**实体（`Part` / `Solid`）；
3. 参数放 `PARAMS`，单位毫米；
4. 零件底面放在 `z=0`，方便贴床；
5. 只允许导入 `build123d` 和 `math`；
6. 不允许 `_` 开头的属性访问，也不允许 `eval` / `exec` / `open` / `getattr` / `__import__` 等动态入口；
7. 脚本上限 64 KiB。

静态检查是纵深防御，真正的隔离在子进程：独立进程组、CPU/文件/句柄限额、超时 SIGKILL、环境变量白名单。build123d、sculta、FreeCAD 与 `cad.engines` 声明的第三方建模引擎都按这套限额执行。不要把它当成多租户沙箱——它假设运行脚本的人就是你。

Windows 上这条链路改成：子进程进 Job Object（关闭即整棵树终止）、管道按 UTF-8 解码、超时用 `TerminateJobObject`；**没有** CPU 时间 / 文件大小 / 句柄数限额，只剩墙钟超时（所有建模引擎子进程都走这套规则）。`print3d capabilities` 的 `sandbox` 字段会如实输出这台机器的实际能力，不要假设它和 macOS / Linux 等价。

**改已有 STEP：**

```text
asset_id = model_write(script, name="bracket-v2", confirm="WRITE bracket-v2")
model_build(asset_id, input="/path/to/bracket.step", confirm=f"BUILD {asset_id}")
```

脚本里用模块全局 `INPUT_STEP` 读取这个 STEP：

```python
from build123d import *

def build_part():
    base = import_step(INPUT_STEP)
    # …在 base 上切孔、加凸台…
    return base
```

`input=` 先把 STEP 复制进当前版本内部的临时目录，只有构建成功后才原子替换 `input.step` 并更新 sha256、原文件名和大小；构建失败会丢弃临时副本，保留之前的 `input.step` 和 sha。`stored_input` 的 sha 始终读取磁盘上的实际文件；之后即使原文件被移动，版本仍然可重建。

**迭代：** 每次改脚本都 `model_write` 追加新版本，再 `model_build`，不要覆盖旧版本。`model_show` 能看到每版的 prompt 和几何，方便比较。

### 5.2 图片 → 参考 → 模型

```text
image(action="import", path="/path/sketch.jpg", name="lamp-base", confirm="IMPORT lamp-base")
# 返回 image_path（工作区内的相对路径，如 references/ref_.../image.png）
# 或者：image(action="generate", prompt="…", name="lamp-base", confirm="IMAGE lamp-base")
  → model_write(script, reference="<image_path>", confirm="WRITE lamp-base")
  → model_build → model_preview        # 默认只贴 iso；attach="all" 看全部
```

需要尺寸验收时，在同一 `model_write` 里加 `spec={...}` 和可选的 `mask="mask.png"`；`model_build` 会返回 `validation`，详见 [6.2 尺寸证据与轮廓比对](#63-尺寸证据与轮廓比对)。注意 spec 的 bbox 只能核对整体包络，孔位、槽宽、壁厚和装配间隙仍需卡尺/切片/实配。

- `image(action="import")` 只从你给的路径读取，副本存进工作区 `references/`；`image(action="generate")` 需要 OpenAI 兼容的 images API key。`model_write` 的 `reference` 必须是**工作区内**路径（`image_path` 就是），直接传外部绝对路径会被 `path_outside_workspace` 拒绝。provider 返回的图片 URL 默认拒绝回环和私网地址；本地图片服务要返回这类 URL 时，请显式设置 `images.<id>.allow_private=true`（或让它返回 `b64_json`）。
- Print3D **不内置视觉模型**。看图的是宿主模型；它负责从图片里读比例、孔位和结构，Print3D 负责把图片存进版本、在预览时回传对比。
- 图片看不到的背面、内部结构和精确尺寸，必须在 prompt 里补，或者改用工程图/STEP。

### 5.3 Blender：有机形状、op 程序与 bpy 脚本

```text
blender_scene(action="build", script, name="organic-shell", confirm="BLENDER organic-shell")
  → preflight：Blender 版本低于 4.2 直接报 blender_too_old
  → 从空场景后台执行 bpy 脚本
  → 导出所有 MESH 对象为 model.stl + model.glb，并保存 scene.blend
  → Cycles 渲染 render_iso / front / top / right.png
  → 同样的几何检查、spec/printability 证据、viewer
```

#### op 程序示例

长构建可以传 `background=True`：工具立即返回 `job_id`，用 `job_status` 轮询完成；取消用：

```text
blender_scene(action="cancel", job_id="j_…", confirm="CANCEL j_…")
```

取消会终止 Blender 进程树，并把该 revision 标记为 `failed`；半成品不会留在 revision 上。该取消只对 `background=True` 启动的 Blender 构建有效。

op 表只编译、不执行：`ops` 生成的 bpy 脚本仍走同一套安全检查、导出、修复、渲染和版本管理。`blender_scene(action="ops")` 返回每个 verb 的键、默认值和一条可运行示例。下面四个 build 程序已在真机 Blender 上验证（watertight，包围盒与标称一致）。

`ops` 编译出的脚本会在每一步前打印 `PRINT3D_OP i/N <verb>`；宿主逐行读取 stdout，结果里的 `ops` 给出每步的相对耗时（`at_s`），超时错误会指出卡在哪个 op。Blender 并发默认上限 2，可用环境变量 `PRINT3D_BLENDER_CONCURRENCY` 调整；超过上限的构建排队，不会同时抢内存。

新建开口收纳盒（90 × 60 × 35）：

```text
blender_scene(action="build", name="enclosure-90", confirm="BLENDER enclosure-90", ops=[
  {"op": "box", "x": 90, "y": 60, "z": 35, "name": "shell"},
  {"op": "box", "x": 85.2, "y": 55.2, "z": 34, "at": [0, 0, 19], "name": "cavity"},
  {"op": "cut", "target": "shell", "tool": "cavity"},
])
```

追加旋钮 revision（Ø38 × 22，倒角 1.2，Ø6 轴孔）：

```text
blender_scene(action="build", asset_id="a_abc123", confirm="BLENDER a_abc123", ops=[
  {"op": "cylinder", "radius": 19, "height": 22, "name": "knob"},
  {"op": "bevel", "target": "knob", "width": 1.2, "segments": 4},
  {"op": "cylinder", "radius": 3, "height": 24, "name": "shaft"},
  {"op": "cut", "target": "knob", "tool": "shaft"},
])
```

L 支架（60 × 40 × 40，两个 Ø6.6 孔）：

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

圆角托盘（80 × 60 × 18，只倒竖边）：

```text
blender_scene(action="build", name="rounded-tray", confirm="BLENDER rounded-tray", ops=[
  {"op": "box", "x": 80, "y": 60, "z": 18, "name": "shell"},
  {"op": "box", "x": 75.2, "y": 55.2, "z": 16.6, "at": [0, 0, 10.7], "name": "cavity"},
  {"op": "bevel_upright", "target": "shell", "width": 6},
  {"op": "bevel_upright", "target": "cavity", "width": 3.6},
  {"op": "cut", "target": "shell", "tool": "cavity"},
])
```

在已打开的 Blender GUI 里执行：

```text
blender_scene(action="attach", port=9876, confirm="ATTACH 9876", ops=[
  {"op": "torus", "major_radius": 20, "minor_radius": 4, "name": "ring"},
  {"op": "paint", "target": "ring", "color": "#C0392B"},
  {"op": "smooth", "target": "ring"},
])
```

调用规则：

- 单位是 mm，零件默认坐在 `z = 0`；`target` 省略时作用于最后碰过的零件。
- `cut` / `unite` / `intersect` 的 `target` 必填：最后创建的对象通常是刀具体，省略会切错。
- `script=` 与 `ops=` 只能二选一，`build` 必须带精确的 `confirm="BLENDER <name|asset_id>"`。`attach` 不带脚本时是只读探针、不需要确认；带 `script=` / `ops=` 时会真的在 GUI 里执行并写截图，必须带 `confirm="ATTACH <port>"`。`rollback` 必须带 `confirm="ROLLBACK <asset_id>"`，确认不符时不会改动任何 revision。op 表覆盖基本体、变换、修饰符、布尔、倒角和材质；顶点级编辑、导入网格、逐面操作仍用 `script=`。
- 适合倒角、布尔、阵列、修改器和 Blender 自带建模工具；不需要 build123d。
- 需要 Blender 4.2+（4.0/4.1 未测，3.x 没有 `wm.stl_export`）。`print3d doctor` 与 `capabilities` 会报告实际版本。
- 只导出 `MESH` 对象。布尔切割用的辅助对象、空物体、相机、灯光记得删掉，否则会一起进 STL。
- 图片输入：`blender_scene(action="build", image="/path/ref.png", ...)`；脚本在 `sys.argv` 的 `--` 之后拿到同一路径。
- 追加版本用 `blender_scene(action="build", asset_id=<id>, confirm="BLENDER <asset_id>")`。
- 统一入口是 `blender_scene`：`build` 生成新版本，`inspect` 查看场景事实/证据，`rollback` 回退到指定版本（之后的 built 版本标记 `rolled_back`，文件保留；需 `confirm="ROLLBACK <asset_id>"`），`attach` 接管已经打开的 Blender GUI（可选，见下；无脚本为只读探针，有脚本需 `confirm="ATTACH <port>"`），`ops` 返回 op 词表（只读）。
- `attach` 需要先在 Blender 里安装 `src/print3d/blender_addon.py` 并启用 Print3D Bridge 插件（默认监听 `127.0.0.1:9876`）。插件启动时生成一次性 token，默认写在 `~/.print3d/bridge-token`（可用 `PRINT3D_BLENDER_TOKEN_FILE` 指定），每次执行都校验；服务端只接受 127.0.0.1 连接，客户端也会核对 bridge 身份，9876 上如果是别的 bridge 会返回 `available=false, reason="foreign_bridge"` 并提示改用无头构建。脚本同样先过静态安全检查；没有 GUI 时 `attach` 返回 `available=false`，headless 的 `build` 完全不受影响。带脚本的 `attach` 确实执行后返回 `writes_performed=true`，不再用“是否返回截图”猜测。
- 旧名 `blender_run` 在 0.5.0 已移除：不再注册、不可调用；改用 `blender_scene(action="build", ...)`。
- 渲染默认为 `render="views"`：四视图 400×300、16 spp、Cycles，一次约 5 秒；`"hero"` 是 1200×900、64 spp 的单角度特写；`"turntable"` 出 8 帧环绕图和 GIF；`"none"` 关闭渲染。渲染失败不会让构建失败，只会记在 `warnings` / `render.error`。
- `save_blend=False` 可跳过 `scene.blend`；`mesh_fit` 等内部调用已经关闭渲染，不会多花时间。
- 导出前自动修复几何：合并重复顶点、重算法线、尝试补洞；修复前后边界/非流形边数写进 `facts.repair`。补不干净时仍会被水密门禁拦下，不会假装成功。
- 每次运行的场景事实（对象、顶点、面、尺寸、隐藏对象、材质、修改器、包围盒）写进 revision 的 `build` 记录，并在该 revision 目录归档为 `facts.json`。
- 传 `spec=`（尺寸/特征声明）后，结果里的 `evidence` 会同时给出几何、尺寸、可打印性三个判决，和 build123d 资产用同一套尺子。
- 场景从空场景开始，`--factory-startup` 的默认立方体不会混进 STL。缺 Cycles addon 时回退 EEVEE，并在 `warnings` 里报 `render_engine_fallback`。

### 5.4 mesh_fit：生成网格 → 真实尺寸

图生 3D 返回的是形状，不是尺寸。`mesh_fit` 把已有网格清理、缩放、居中落地、减面并导出：

```text
mesh_fit(
  asset_id="a_…",                 # 或 source="/path/model.stl"
  size_mm=[116, 101, 44],         # 已知三轴尺寸：精确缩放
  name="product-shell",
  max_triangles=145000,
  confirm="FIT product-shell",
)
```

不知道三轴、只知道最长边时，用等比模式：

```text
mesh_fit(source="/path/model.stl", max_dimension_mm=120, name="display-piece",
         confirm="FIT display-piece")
```

细节：

- `size_mm` 和 `max_dimension_mm` 二选一，都不给会报参数错误；
- 内部会合并重复点、补边界洞、重算法线，缩放后 XY 居中、底面落到 `z=0`，再减面；
- `max_triangles` 默认 145,000，是为了让四视图预览完整渲染；超过 150,000 的预览会抽样成线框，不是几何上限；
- 尺寸来自厂商规格或你的测量，不要拿生成网格的 bbox 当设计尺寸；
- 同时传 `image=` 时，`mesh_fit` 会做**比例校准**：从参考图推导剪影，比较它的宽高比与模型最大两个包围盒尺寸之比，偏差超过 10% 写入 `aspect`（`verdict: "warn"`，附 `reference_ratio` / `model_ratio`）。这只是正交前视的比例检查，不是形状检查；偏差大时用 `size_mm=[x,y,z]` 重新校准，或只把它当剪影证据。

#### 3MF 网格编辑：mesh_inspect / mesh_compare / mesh_hole_resize / mesh_repair

除了资产里的 STL/STEP，也可以直接读写在 workspace 内的 `.3mf` 文件。四个工具都在 `all` 层：

```text
mesh_inspect(source="files/part.3mf", axis=2)     # 只读：对象统计 + 孔洞候选（hole_id）
mesh_compare(source_a="files/a.3mf", source_b="edits/b.3mf")   # 只读：顶点/面/体积/水密
mesh_hole_resize(source="files/part.3mf", out_path="edits/part-10mm.3mf",
                 hole_ids=[0], target_diameter_mm=10.0,
                 confirm="RESIZE edits/part-10mm.3mf")            # 写新文件
mesh_repair(source="files/part.3mf", out_path="edits/part-fixed.3mf",
            confirm="REPAIR edits/part-fixed.3mf", fix_normals=False)
```

- `source` / `out_path` 是 workspace 相对路径；source 必须存在、两者都以 `.3mf` 结尾。写入工具不会覆盖 source（`out_path` 不能等于 source），写完后会自动重新解析验证。
- 孔洞检测是截面圆拟合的启发式结果，不是 B-rep 语义；`hole_id` 只在同一组 `axis` / `num_planes` / `min_hole_diameter` / `min_confidence` 下有效，`mesh_hole_resize` 要传和 `mesh_inspect` 相同的参数。
- 保留 3MF 的元数据、切片器配置、缩略图和 triangle 属性；但组件实例的变换只保留、不解释：只有 mesh 对象被编辑。
- 这些工具按文件路径工作，不创建 asset revision；需要版本追踪时把 3MF 放进 workspace，并把输出放到新路径。结果再用 `mesh_inspect` 或 `model_measure` 复核尺寸/水密。

#### 图生模的检查循环

生成/Blender 出图后，不要直接切片：先 `model_preview(quality="render")` 拿到四视图，用宿主的多模态能力（`read_image` 打开渲染图与参考图并排）对照，**列出至少 3 条具体差异**（比例、特征位置、对称性、朝向、局部缺失），再决定改 `ops`/脚本还是改尺寸。最多迭代 3 轮：同一差异两轮都改不掉，就换路线（`route` 重判）或请用户确认取舍。相似度用 `model_likeness` 量化；只有渲染和图都看过、IoU 也报过，才算看过“像不像”。

### 5.5 云端生成：Tripo AI / 腾讯混元 3D

云端 provider 是异步任务：提交 → 轮询 → 下载 → 转 STL → 建资产 → 预览。不需要本机能跑模型。

多视图：`generate` 的 `images=[...]` 一次接收 2–4 个视角，顺序为 `front`（必填）、`left`、`back`、`right`；也可以写成 `[{"view": "front", "path": "..."}, {"view": "left", "path": "..."}]`。Tripo 与混元（`hunyuan` / `hunyuan_openai`）都支持；`capabilities` 里每个 provider 的 `views` 字段给出可用视角。`images` 与 `prompt`/`image` 互斥。

提交前会先做**同物判定**：`check_views` 对每个非正面视角与正面比较轮廓 IoU 和颜色直方图相关度，明显不是同一物体的组合会被直接拒绝（`[invalid_argument] The images do not look like the same object...`），并报出每个 pair 的 `iou`/`colour`/`score`。低置信度会放行但返回 `views_check.status="uncertain"` 提示核对。图片本来就不相关时，如实告知用户图片不符合多视图要求（同一物体、同一光照、纯色背景、正面视角），不要绕过检查硬提交。确实要跳过可传 `options={"verify_views": false}`，但 provider 仍会计费。

本地路线（参数化 / Blender）也接受多张参考图，但语义不同：`model_write(images=[...])` 和 `blender_scene(action="build", images=[...])` 使用同一套视角名（`front` 必填，2–4 张），每个视角图存进 revision（`reference-<view>.<ext>`）并记录在 `reference_meta.views`。**图片不参与几何生成**：参数化仍只按脚本建模，多图的价值是验收与追溯——`model_likeness(asset_id=...)` 不传 `masks` 时会自动对每个已存视角推导 mask 并逐个比对，Blender 构建还会把这些图作为视图参考空物体放进场景（不参与布尔与导出）。单张图片继续用 `reference=` / `image=`。

```text
generate(action="cloud", provider="tripo", prompt="…", name="lamp-shade",
               confirm="CLOUD lamp-shade")
  → 立即返回 job_id
  → job_status(job_id)
  → 结果资产：model.stl、几何检查、viewer
```

可选 `size_mm=[x,y,z]` 或 `max_dimension_mm`：生成后自动走同一套 mesh fit，直接落到毫米。

配置与注意事项：

- Tripo 用 `TRIPO_API_KEY`；混元用 `HUNYUAN3D_API_KEY`（OpenAI 兼容模式），也支持旧的腾讯云 TC3 模式。
- 云端网格通常不带物理单位，`scale` 默认 1000 只是与厂商导出习惯对齐；**请按生成后的 bbox 调整**。
- 每次生成消耗 provider 额度，`usage` 会记录 `credits_consumed` 等字段。
- prompt 和参考图会离开本机，发给对应 provider；敏感图片不要用云端路径。
- 模型下载默认拒绝回环、私网和链路本地地址；本地或自建 provider 需要显式设置 `providers.cloud.<id>.allow_private=true`。
- 失败时看 `job.error.message` 和 `task_id`；轮询超时由 provider 配置的 `timeout_s` 控制。

### 5.6 本地部署模型：任何能写 STL 的命令

你可以在本机部署 TripoSR、Hunyuan3D、ComfyUI 等模型/服务；Print3D 不下载权重，也不绑定框架，只负责调用你配置的命令。任何能读提示词/图片、写出 STL 的本地命令都能接进来：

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
  → 后台任务，命令在 clean env 中运行，cwd=<outdir>
  → 必须写出 <outdir>/mesh.stl（或 stdout 打印 {"mesh": "/path/model.stl"}）
  → Print3D 建资产、算几何检查、附 reference
```

占位符：`{prompt}`、`{image}`、`{outdir}`、`{name}`、`{mode}`。`command` / `args` 可以是列表或字符串；字符串按 `shlex` 切分，不经过 shell。这是「用户信任本机命令」的边界，不要配置来路不明的脚本。

### 5.7 建模引擎（`engine=`）

`model_write` 保存的是某个**建模引擎**的脚本——真正在 `model_build` 里执行它的后端。本版内置以下引擎，5.1 的所有例子不用改（默认 `build123d`）：

- `build123d`（默认）：参数化 B-rep（Python + OpenCascade），脚本规则见 5.1。
- `sculta`（原 Forma）：外部无头多面体引擎。Sculta 脚本以毫米为单位，每个版本只产出一个 part；导出水密网格到 STL，以及用平面片回退的 STEP。它不能导入 STEP：对 `sculta` 资产传 `model_build(input=...)` 会被拒绝，要 STEP 输入就用 `build123d` 或 `freecad`。需要本机有 Sculta CLI：`npm install -g sculta-3d` 并让 `sculta` 在 PATH 中，或在 `config.json` 的 `cad.sculta_path` 填可执行文件路径。
- `freecad`：FreeCAD 的无头 Python 引擎（`freecadcmd`）。脚本使用 FreeCAD 自带的模块（最常见是 `Part`），在毫米单位下定义 `build_part()` 并返回 Part 形状（也可以返回形状列表）。导出 `model.stl` / `model.step`，也支持 STEP 输入：`build_part()` 里用 `Part.read(INPUT_STEP)`。需要本机安装 FreeCAD（`freecadcmd --version` 可用）；macOS 会自动找 `/Applications/FreeCAD.app`，其他安装方式在 `config.json` 的 `cad.freecad_path` 填可执行文件路径。允许的 import：`FreeCAD`、`Part`、`Sketcher`、`Draft`、`Mesh`、`MeshPart`、`Import`、`ImportGui`、`PartDesign`、`BOPTools`、`math`；`build_part()` 必需，其余静态限制与 build123d 脚本相同（见 5.1）。注意 `Vector` 属于 `FreeCAD` 模块（`import FreeCAD as App; App.Vector(...)`），不在 `Part` 里。

`capabilities.engines` 列出已注册引擎（默认引擎在前）：

```json
{"name": "build123d", "available": true, "default": true, "parametric": true, "step_input": true, "outputs": ["stl", "step"], "version": "0.13.0"}
{"name": "sculta", "available": false, "default": false, "parametric": false, "step_input": false, "outputs": ["stl", "step"], "reason": "Sculta CLI not found", "hint": "..."}
{"name": "freecad", "available": true, "default": false, "parametric": true, "step_input": true, "outputs": ["stl", "step"], "version": "26.3.0"}
```

可用的引擎带 `version`（引擎报告的版本）；`reason`、`hint` 只在引擎不可用时出现。`route` 返回的 `availability` 多了 `engines`（本机此刻可运行的引擎名）和 `step_input`（接受 `model_build(input=...)` 的可用引擎名）。STEP / hybrid 路线按 `step_input` 判定，例如只装 FreeCAD 也能走 STEP，不再只看 build123d。

- `model_write(script, name="cube", confirm="WRITE cube", engine="build123d")` 选择引擎。引擎名写在该版本的 `kind` 字段里，由 `model_write`、`model_build` 作为 `engine` 返回；`model_show` 的每条 revision 行也带 `engine`（非参数化版本就是它自己的 kind，例如 `blender` 或 `cloud`）。之后的 `model_write(asset_id=...)`、`model_build` 自动沿用该版本的引擎，不用再写 `engine=`。
- 一个资产只属于一个引擎：用另一个引擎往同一资产写版本会报 `invalid_argument`，请新建资产。这样同一版本历史的评审口径保持一致。
- 脚本语言和静态检查属于引擎：build123d 要求顶层 `from build123d import *`，只允许 import `build123d` 和 `math`（见 5.1）；其他引擎接受自己的源文件。
- 构建之后与引擎无关：`model_build` 仍返回 `model.stl` / `model.step`（引擎能导出时）、`checks`、`validation`、`print_gate`、`viewer`；`model_measure`、`printability_check`、`slice`、打印机工具只认文件，不认引擎。
- 未知的 `engine=` 返回 `adapter_unknown`，`details.available` 给出可选引擎。已注册但依赖缺失的引擎会以 `available: false` 留在 `capabilities.engines` 并带 `reason`、`hint`；脚本可以先存，`model_build` 会带着同样提示让该版本失败。

引擎契约是 `print3d/engines.py` 里的 `Engine` 协议，引擎注册在适配器注册表的 `cad` 桶。内置引擎是该协议的 Python 实现；第三方引擎可以用 `cad.engines` 按 5.8 的 JSON 协议接入。不要和 `recipe(engine=...)`（配方种类：`cad` 或 `blender`）以及 `model_preview` 的 `engine` 字段（渲染器：`software-raster` 或 `blender-cycles`）混淆。

### 5.8 配置声明第三方引擎（`cad.engines`）

不用改 Print3D 源码：在 `config.json` 的 `cad.engines` 里声明一个外部命令，它就会和内置引擎一起出现在 `capabilities.engines`，用 `model_write(..., engine="mycad")` 调用。引擎可以是任何语言写的可执行程序，Print3D 通过子进程 + JSON 和它交互。

```json
{
  "cad": {
    "engines": {
      "mycad": {"command": ["/absolute/path/to/mycad-bridge"], "parametric": true, "step_input": false}
    }
  }
}
```

`command` 是 argv 列表（不经过 shell）；`command[0]` 可以写绝对路径或相对于 Print3D 进程工作目录的路径（不依赖 shell 的 PATH 查找）。`parametric`、`step_input` 是能力声明（默认 `true` / `false`）；引擎名必须以小写字母开头、最多 32 个字符，且不能和内置引擎重名。Print3D 把请求写成一个临时 JSON 文件，执行 `<command...> <request.json>`，从 stdout 读取一个 JSON 对象（日志写 stderr）。每个请求都带 `"protocol": "print3d-engine/1"` 和 `"action"`：

| action | 请求字段 | 期望的响应 / 副作用 |
| --- | --- | --- |
| `probe` | — | `{"available": true}`；不可用时 `{"available": false, "reason": "...", "hint": "..."}` |
| `check` | `source`（源码文本） | `{"ok": true, "errors": [], "warnings": []}`；`errors` 非空会拒绝保存（元素可以是字符串或 `{"message": "..."}`） |
| `build` | `source_path`、`workdir`、`input_step`（可为 `null`）、`timeout_s` | 把 STL 写到 `<workdir>/model.stl`（也可以写 `model.step`），再返回 `{"ok": true, "checks": {...}}` |

`build` 失败时返回 `"ok": false`，可用 `error` / `hint` 说明原因；退出码非零、stdout 不是 JSON、或声称成功却没写 `model.stl` 都算失败。`step_input` 为 `false` 时给这个引擎传 `model_build(input=...)` 会被拒绝。源码上限 64KB 由 Print3D 统一把关；`check` 和 `probe` 各自有 15 秒超时。构建之后仍走同一套验收、`print_gate`、切片和打印流程。

### 5.9 查看、安装和升级引擎

```bash
print3d engines                     # 引擎状态：版本、可执行文件、安装命令（JSON）
print3d engines install build123d   # 安装或升级 build123d（pip 或 uv）
print3d engines install sculta      # 全局安装或升级 sculta-3d（npm）
print3d engines install freecad     # 不会自动安装：只给出下载地址的提示
```

`print3d engines` 复用 `capabilities.engines` 的探针，并额外给出 `executable`（build123d 是解释器）与 `install`（可自动安装的引擎才有）。可自动安装/升级的只有两个引擎：`build123d`（安装到探测到的 `cad.python` 解释器；未单独配置时就是 Print3D 自己的解释器。用该解释器的 `pip install --upgrade "build123d>=0.9,<0.15"`，只更新引擎、不动 Print3D 本身；该解释器没有 pip 时改用 `uv pip install --python <该解释器> --upgrade "build123d>=0.9,<0.15"`）和 `sculta`（`npm install --global sculta-3d`）。FreeCAD 是桌面应用：`print3d engines install freecad` 返回 `invalid_argument` 并给出下载地址；`cad.engines` 的第三方引擎也由各自的安装方式处理。**安装命令只在显式运行这条 CLI 时执行**——`print3d serve` 和任何 MCP 工具都不会自动安装软件。

引擎探针有短暂缓存：`capabilities` 的就绪快照 60 秒、build123d 版本探测 300 秒；`cad.engines` 的第三方引擎只在可用时缓存 60 秒，不可用结果不缓存。sculta 版本按可执行文件 mtime/size 缓存。刚修好环境后若仍显示旧结果，等缓存过期、重启服务，或运行 `print3d engines install ...`（会清空能力缓存）。

`print3d doctor` 的 `cad` 检查在缺 build123d 时是 `warn`（不影响 `doctor` 的 `ok`），修复命令指向 `print3d engines install build123d`（0.9.0 及更早时该项为 `fail`；0.9.1 起改为 `warn`）。这一项只检查 build123d：安装 FreeCAD 不会让它变成 `pass`，全部引擎的状态看 `print3d engines`。它在原来的 `cad` 检查之外，为每个非默认引擎追加 `engine:<name>` 检查：可用是 `pass`，缺失是 `warn`（不影响 `doctor` 的 `ok`）。如果启动时**所有**建模引擎都不可用，`print3d serve` 会向 stderr 打一行提示（提示运行 `print3d engines`），不会污染 stdio 的 JSON-RPC。

---

## 6. 预览、工程图与导出

### 6.1 四视图预览

`model_preview(asset_id, revision="", quality="raster", attach="iso")` 把 STL 渲染成 ISO / FRONT / TOP / RIGHT 四视图，以图片内容返回给宿主。默认 `quality="raster"` 用软件光栅，毫秒级；`quality="render"` 用本机 Blender Cycles 出图（固定 400×300 四视图，约 5–10 秒）。响应里的 `engine` 会标明 `software-raster` 还是 `blender-cycles`；Blender 不可用时自动回退光栅并给出 `render_error`。`attach` 控制内联图片：`iso`（默认，只贴一张）、`all`（全部视图 + 概念图）、`none`（只返回路径）；图片始终写入 `cache/previews/`。它只写缓存，不改资产，所以不需要 `confirm`。

传 `attach="all"` 且版本有 reference 时，预览会把概念图和渲染图并排返回，方便对比「要的」和「做出来的」；默认只贴一张，避免一次把四张图灌进上下文。预览图丢失或想换尺寸时可以重跑；它不是交付物。

### 6.2 尺寸证据与轮廓比对

0.2.0 增加两层**可选**证据；0.3.0 在此基础上增加孔/壁厚特征与版本对比。它们都不改变建模、切片和打印链路；不传 `spec` 时旧工作流完全不变。

0.2.0 引入随 revision 保存并记录 SHA-256 的 `spec.json` / mask、从 STL 实测尺寸和体积的 `model_validate`、构建时的自动 validation、单视图 `model_likeness` 与 overlay，以及按任务 profile 区分的完成条件。0.3.0 增加 `features`（孔/壁厚）、`model_measure` 与 `model_diff`，完整变更见 [README 的「历史版本」](../README.md#历史版本)，操作细节如下。

```text
model_write(..., spec={...}, mask="mask.png")   # 随 revision 保存
model_build(...)                                  # 自动返回 validation
model_validate(asset_id)                          # 单独复算尺寸/特征
model_measure(asset_id)                           # 壁厚、孔（STEP/STL 回退）、平面间隙
model_diff(asset_id, from_revision, to_revision)  # 版本间几何差异
model_fit(asset_a, asset_b, checks=[...])        # 间隙/干涉/孔轴配合
model_assembly(parts=[...], gap_mm=0.2)          # 多件接触图
model_split(asset_id, cuts=[...], connector={...})  # 平面切件 + 销孔 + 装配图
model_likeness(asset_id)                          # 单视图 IoU + overlay
```

#### 任务 profile

`spec.profile` 决定什么算完成：

| profile | 尺寸门禁 | 视觉证据 | 人工复核 |
| --- | --- | --- | --- |
| `concept` | 不启用 | 不启用 | 必须 |
| `photo_replica_planar` | 至少一个命名尺寸 | 默认必需 | 必须 |
| `organic_reference` | 不启用 | 默认必需 | 必须 |
| `parametric_part` | 至少一个命名尺寸 | 不启用 | 不需要 |
| `assembly` | 至少一个命名尺寸 | 不启用 | 必须 |

#### spec 示例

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
      "note": "卡尺测量，含两侧耳"
    }
  ],
  "features": [
    {"id": "mounting_hole", "type": "hole", "diameter_mm": 3.4, "count": 4, "tolerance_mm": 0.2, "source": "user"},
    {"id": "bore", "type": "hole", "diameter_mm": 10.0, "count": 1, "position_mm": [0, 0], "position_tolerance_mm": 0.3, "source": "user"},
    {"id": "wall", "type": "wall", "min_mm": 2.0, "tolerance_mm": 0.3, "source": "user"}
  ]
}
```

- `measure` 只支持 `bbox_x`、`bbox_y`、`bbox_z`、`bbox_max`、`bbox_min`、`volume_cm3`（别名 `width`/`depth`/`height`/`max_extent`/`min_extent`/`volume`）。
- 这些是 STL 坐标系里的轴向包络，**不是**孔位、槽宽、壁厚或配合间隙。需要这些量时用 `features`（v2）或 `model_measure`，不要用 bbox 猜。
- `schema_version=2` 增加 `features`：`hole` 按直径（±`tolerance_mm`，默认 0.1）与数量匹配孔；`position_mm: [x, y]` 只在 `count=1` 时可用，按孔轴在 XY 的投影位置匹配，`position_tolerance_mm` 默认 0.5。`wall` 用 STL 射线采样的 p5 壁厚与 `min_mm` 比较。v1 spec 仍可读，保存时升级为 2。
- 有 STEP 时孔/平面间隙来自 B-rep；没有 STEP 时自动回退到 STL 的 Z 轴截面圆环检测，只覆盖平行于 Z 的孔，圆柱凹坑会按盲孔报告，结果带 `method=stl_sections`。
- `source=measured` 或 `user` 的 required 尺寸超差才 `blocking=true`；`listing`/`assumed` 只告警。
- spec 可直接内联，也可用 `spec_path` 指向工作区 JSON；两者都随 revision 复制为 `spec.json` 并记录 sha256。

#### 验证状态

`model_validate` / `model_build.validation` 返回：

- `pass`：所有 required 的 trusted 尺寸都在公差内（`complete` 仍可能因视觉证据/人工复核为 false）；
- `warn`：只有非阻断尺寸超差（listing/assumed，或 `required=false`）；
- `needs_evidence`：某个 required 尺寸无法测量；完全没传 spec 时 `model_validate` 也返回此状态；
- `fail`：required 的 measured/user 尺寸超差，`blocking=true`。

`complete=true` 只表示当前证据契约满足，`remaining_evidence` 列出还缺什么。`photo_replica_planar`、`organic_reference`、`assembly` 还要求人工复核，不能只凭数值宣称验收。mask 缺失不会改写 `validation.status`，但会保留在 `remaining_evidence` 中；`model_validate` 不替 `model_likeness` 记分。

#### 轮廓比对

`model_likeness` 比较一个明确视图的 mask：

```text
model_likeness(asset_id="a_…", view="front", mm_per_px=0.25)
```

- 白色/不透明为物体，黑色/透明为背景；孔洞要保留；
- 没有 `mm_per_px` 时是 `shape_only`，只比形状，不量尺寸；
- `iou` 是声明视图的原始值；`shape_iou` 只做诊断；`better_pose` 只是旋转/镜像提示，不会替换 IoU；
- `severity` 是启发式分级，`advisory=true`、`blocking=false`，不会自动阻断切片；
- 返回参考图与 overlay PNG。overlay 只写 `cache/likeness/`，不改资产；
- 多视图用 `masks={"front": "front.png", "top": "top.png"}` 一次传每个视图各自的 mask：返回 `views[]`、`mean_iou` 与最差视图 `worst_view`；每个视图独立 overlay；revision 里已存多视角参考（`model_write(images=...)` / `blender_scene(images=...)`）时，不传 `masks` 也会按视角自动推导并逐个比对；
- 没有显式 mask、但 revision 带参考图、或调用时传了 `image=` 时，`model_likeness` 会**自动从参考图推导 mask**（alpha 优先；否则用边框估计背景 + Otsu + 最大连通域），返回 `mask_source: "derived:<method>"` 与 `mask_derived`。推导失败（背景与物体颜色太近、物体几乎占满画面）会报 `not_found` 并提示改用 `mask=`；自动掩膜只适合背景干净的产品图/渲染图；
- 走有机路线（`concept` / `organic_reference` / `photo_replica_planar`）且 `route_check` 为 `ok` 时，**切片前必须报出 `mean_iou`（或声明视图的 `iou`）**；`model_report` 会把这个数字写进报告。IoU 低时先改几何或重跑生成，不要直接切片；
- 没有比例尺/已知尺寸平面时，不要给绝对 `mm_per_px`。

#### 特征测量与版本对比

`model_measure` 对一个 revision 做完整测量，`model_diff` 比较两个 revision 的几何变化：

```text
model_measure(asset_id="a_…", revision="v002")   # bbox/体积 + 壁厚 + STEP 孔/平面间隙
model_diff(asset_id="a_…", from_revision="v001", to_revision="v002")
```

- `model_measure` 优先用 `model.step` 读孔/平面间隙；没有 STEP 时孔自动走 STL Z 轴截面回退（`source=stl_fallback`），平面间隙仍需要 STEP。`walls` 始终可用。`min_feature_mm` 取壁厚 p5 与最小平面间隙的较小值。
- 壁厚是射线采样估计（p5 为保守值，并附 `confidence`），不是 CAD 公差；孔在 STEP 下按圆柱面分类，外圆柱会被排除，倒角/沉孔可能多计；STL 回退只检测 Z 轴孔。
- `model_diff` 用体积/bbox/三角数判断增材、减材或形状变化，并给出采样表面距离（mean/p95/max）。它是采样距离，不是 CAD 偏差。
- `model_fit` 比较两个 revision（`asset_a` / `asset_b`）在同一 STEP 坐标架下的最小距离、干涉体积与平行孔/轴配对。`checks` 支持 `clearance`（最近距离）、`interference`（公共体积）和 `hole_shaft`（孔径−轴径的间隙、轴偏移）；没有 STEP、没有配对或未声明检查时为 `needs_evidence`，不会把未知当通过。
- `model_report` 把 spec 判定、实测尺寸/特征、壁厚置信度、可打印性和最新切片记录写成一个自包含 `report.html`，浏览器打开后可打印成 PDF；它整理证据，不是合规证书。
- `model_validate` 在 spec 含 `features` 时会自动调用同一套 STEP/STL 测量；STEP 和 STL 都无法给出孔证据时才是 `needs_evidence`，不会误判失败。

### 6.2.1 分件装配（model_split）

`model_split(asset_id, cuts=[{point, normal}], gap_mm=0.2, connector={type:"dowel", diameter, depth, clearance})` 把已建的参数化 revision 按 1–3 个平面切成装配件。每件成为**独立资产**（各自 `model.stl` / `model.step` / viewer），切面按 `gap_mm/2` 各让一半，所以装回去正好留出间隙；给了 `connector` 时在每个配合面上钻**共轴**的销孔（孔径 = 销径 + clearance，两侧钻在同一个基准点，不会因为间隙错位）。

语义是物理切分：两个平行平面切出 3 件；某个平面没切到某件时该件保持完整，工具会报告实际件数与预期件数。返回 `parts[]`（每件的资产、孔数、体积、viewer）与 `assembly`（自动复用 `model_assembly` 的接触图）。**只支持 build123d 件**：网格件没有可复现的切割历史，`model_split` 会拒绝并提示改走 Blender 脚本；接缝位置、销径、公差由调用方决定，工具不替你判断“该在哪切”。

`model_assembly` 对 2–6 个已建 part 做两两 STEP 距离：`min_distance_mm <= gap_mm` 记为 `contact`，公共体积 > 0 记为 `interference`，否则 `clear`；缺 STEP 时返回 `needs_evidence`。它复用 `model_fit` 的 B-rep 距离，不做运动学或公差分析。传 `pairs=[{id, a, b, min_gap_mm, allow_overlap, required}]` 时再对声明的接口逐对判定：互穿且未允许 → `fail`，间隙小于 `min_gap_mm` → `fail`，`required=false` 只记 warning；`a`/`b` 可用 asset_id 或 asset_id@revision，也可传列表：间隙取所有组合的最小值，干涉体积求和，任一组互穿即 `fail`。只有列出的接口会被判合格，未列出的关系只测量、不判定。

推荐顺序：`model_write(spec, mask) → model_build → model_validate → model_measure`（需要细节时）`→ model_fit`（配合件）`→ model_assembly`（多件装配）`→ model_report`（需要留档时）`→ model_preview → model_likeness → 人工复核 → printability_check → slice(action="plan")`。尺寸失败时先改脚本或证据，不要把 `build.ok` 当验收。

### 6.3 交互式 viewer

构建成功时（`model_build`、`blender_scene`、`mesh_fit`、`generate(action="local")` / `generate(action="cloud")`）会自动生成：

```text
assets/<asset_id>/viewer.html
assets/<asset_id>/<模型名>-viewer.html   # 同名硬链接，标签页显示模型名
```

一个资产只有一个 viewer：累计面数放得下时内嵌**全部已构建版本**，历史过多时只保留最新的可容纳子集（其余版本省略），右上角下拉切换。打开后支持旋转、平移、缩放、双击复位、自旋、截图、导出 STL。它是单文件、无 CDN、无服务端，可以直接发给别人。

需要手动刷新或指定默认版本时：

```text
model_view(asset_id, revision="v001", confirm="VIEW <asset_id>")
```

### 6.4 工程图

```text
model_drawing(asset_id, confirm="DRAWING <asset_id>")
  → drawing.svg / drawing.dxf
```

第三角四视图（front/top/right/iso），正交视图带虚线隐藏线，等轴测按惯例不画隐藏线，1:1 真实毫米，带视图标签。适合给供应商或同事看传统图纸；几何仍以 STEP 为准。

### 6.5 导出

```text
asset(action="export", asset_id, artifact="stl", confirm="EXPORT <asset_id>")
asset(action="export", asset_id, artifact="step", confirm="EXPORT <asset_id>")
asset(action="export", asset_id, artifact="script", confirm="EXPORT <asset_id>")
asset(action="export", asset_id, artifact="svg" | "dxf", confirm="EXPORT <asset_id>")
```

`artifact` 只接受 `stl`、`step`、`script`、`svg`、`dxf`；默认落到工作区 `exports/`。`out_path` 也必须解析到工作区内，不能借导出覆盖工作区外的文件。

G-code 不走 `asset(action="export")`：切片产物在 `slices/<slice_id>/plate_1.gcode`，统计在 `slices/<slice_id>/statistics.json`（是否生成统计取决于切片器）。

---

## 7. 可打印性检查与摆放

两个只读工具，不需要 `confirm`，不改资产：

```text
printability_check(asset_id, target="u1", revision="")
orientation_plan(asset_id, target="u1", limit=3)
```

`printability_check` 给出：

- 水密性：`watertight`、`boundary_edges`、`nonmanifold_edges`、`degenerate_triangles`；不水密会报 `not_watertight` error 并扣分；
- 包围盒 / 体积；
- >45° 悬垂面积与占比；
- 支撑体积估计；
- 热床接触面积、是否超出目标热床；
- 薄壁估计（射线法，5% 分位最小值、<1.2 mm 面积占比）；
- 0–100 分和可执行的 issue / hint。

`orientation_plan` 枚举 24 个轴向摆放（6 个朝下轴 × 4 个平面旋转），按悬垂、支撑估计、高度、热床接触排序，返回推荐旋转矩阵、`down_axis`、`spin_deg` 和候选指标。它是建议，**不会自动改写资产**；把推荐旋转应用到切片器或脚本里，再重跑检查。

`design_rules(process="fdm"|"resin")` 返回带出处的厂商设计下限：FDM 来自 Prusa Knowledge Base，树脂来自 Formlabs Form 4 设计规格。默认只返回 `value_source: "source"` 的规则；内部保守默认值（如孔轴间隙）以 `withheld` 计数隐藏，传 `include_defaults=true` 才返回。它只给约束，不会改写模型。

评分是几何启发式，不是 FEM，也不替代真实切片。薄壁是射线采样估计，支撑体积按「悬垂面积 × 高度 × 0.25」估算，最终支撑量以切片器为准。

推荐顺序：

```text
model_build → printability_check → （有问题）orientation_plan → 改脚本/重摆
→ printability_check → slice(action="plan")
```

---

## 8. 切片

切片器是外部进程：Print3D 只调用你已安装的 OrcaSlicer CLI，不链接、不分发 GPL 代码，也不改你的 vendor 预设。

### 8.1 配置切片目标

在 `<workspace>/config.json` 的 `targets` 下加一个目标：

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

关键字段：

| 字段 | 作用 |
| --- | --- |
| `printer_model` | 必须与打印机配置的 `model` 一致，`send` 会核对 |
| `slicer` / `slicer_path` | 切片器类型和 CLI 绝对路径 |
| `machine` / `process` / `filament` | Orca 预设路径；也可以是扁平化的单文件 profile |
| `overrides` | 固定的 process 覆盖，如层高 |
| `timeout_s` | 外部切片进程超时 |

路径必须是绝对路径，文件必须存在且可读。`slice(action="capabilities")` 会告诉你每个 target 是否 `ready`、slicer 版本、bed 尺寸。

### 8.2 先 dry-run

```text
slice(action="capabilities")
slice(action="plan", asset_id="a_…", target="u1",
           options={"material": "PETG", "layer_height": 0.24})
```

`slice(action="plan")` 不写文件，返回：解析到的 presets、将执行的命令、几何检查、参数摘要，以及 `slice(action="run")` 需要的**精确确认串**（形如 `SLICE <asset_id> u1`）。

`slice(action="plan")` 与 `slice(action="run")` 默认都有水密门禁：STL 有边界边/非流形边或为空时直接返回 `not_printable`，不会把开口模型送去切片。确属故意开口（例如后续手工补面）时才传 `allow_open=True`；`model_build` / `blender_scene` 的结果里也有 `print_gate` 或几何判决，可在建模阶段就看到。传 `require_checkpoint=True` 时还会要求该 revision 有与当前 spec 哈希一致、状态为 `pass` 或 `warn` 的验收检查点：`model_build` 在存在 spec 时会自动写入，改动 spec 后旧检查点自动失效，`blender_scene(action="inspect")` 会回显 `validation`、`validation_stale` 与原因。

### 8.3 运行与检查

```text
slice(action="run", asset_id="a_…", target="u1",
          confirm="SLICE a_… u1",
          options={"material": "PETG", "layer_height": 0.24,
                   "infill": "gyroid", "infill_density": 30, "strength": "strong"})
  → job_id
slice(action="inspect", slice_id="s_…")
```

`slice(action="inspect")` 返回层数、预计时间、耗材、`printer_model`、G-code 路径和 warnings。切片失败时先看 job 的 stderr 和 `slice(action="inspect")` 的 warnings，再查预设路径/切片器版本。

切片记录里的 `options` 是**你提交的原始请求**，`effective_options` 是规范化并叠加槽位/材料推断后的值，`effective` 块给出可证明的 profiles、G-code 统计与 warnings（`complete=false`，表示不含完整预设解析）；旧记录可能没有 `effective_options`。失败 revision 对 `printability_check`、`orientation_plan`、`model_measure`、`model_fit` 同样不可读。

`options` 里的控制键是严格解析的：`allow_open` 必须是 JSON 布尔值（`"false"`、`0`、`1` 都会报错），`require_checkpoint` 必须是 JSON 布尔值，`slot` 必须是整数或整数字符串，`timeout_s` 必须是非负有限数值（数字字符串可用）；非法值在加载模型前就返回 `invalid_argument`。

成功切片默认会复用：缓存键覆盖 STL 内容、切片器实际读取的每个预设文件（含同目录 `inherits` 父文件）、切片器二进制和全部参数，完全相同的请求会从 `<workspace>/cache/slices/` 取回 G-code，而不是重跑切片器；`slice(action="inspect")` 的 metadata 里会带 `reused: true` 与 `cache: "hit"`。缓存按上限 256 MB 修剪，超过 6 小时的条目在下次写入时清除；删除 `cache/slices/` 可强制全部重切。以下两种情况不会复用、仍会真实切片：配置了 `datadir` 的目标（用户预设树没有内容哈希，无法证明输入一致）；预设的 `inherits` 父文件不在同一目录（跨 vendor/shared 目录的继承链无法完整哈希，冷切比错误命中安全）。缓存只复用完全相同输入，不会跨 target 或参数复用。

### 8.4 常用参数

| 参数 | 取值 / 说明 |
| --- | --- |
| `material` | PLA / PLA+ / PETG / ABS / ASA / TPU / PC / PA 等；自动匹配喷嘴与热床温度 |
| `layer_height` | 0.05–1.0 mm |
| `infill` | grid / gyroid / honeycomb / cubic / concentric / triangle / line / rectilinear / zigzag / crosshatch / lightning / adaptivecubic / supportcubic |
| `infill_density` | 0–100%；`-1` 表示沿用预设 |
| `strength` | `light` / `normal` / `strong`，映射墙数和顶/底层数；也可单独传 `walls`、`top_shells`、`bottom_shells` |
| `bed_temp` / `nozzle_temp` | 显式覆盖材料默认温度 |
| `build_plate` | `textured_pei` / `smooth_pei` / `cool_plate` / `engineering_plate` / `supertack` / `textured_cool` |
| `flow_ratio` | 0.5–1.5，写入 `filament_flow_ratio` |
| `pressure_advance` | 0–0.2，写入 `pressure_advance` 并启用 |
| `line_width` / `outer_wall_line_width` / `inner_wall_line_width` / `top_surface_line_width` | 线宽 mm；流量和线宽要一起看 |
| `arc_fitting` | 是否输出 G2/G3 圆弧；Klipper 支持时开启，圆孔更圆、文件更小 |
| `fan_speed` / `aux_fan_speed` / `fan_first_layers` | 模型风扇、辅助/腔体风扇、前几层关风扇 |
| `printer` + `slot` | 绑定打印机和耗材槽；自动取槽的材质/颜色，材质冲突会拒绝 |

材料温度会按 `material` 自动映射；需要精调时用 `bed_temp` / `nozzle_temp` 显式覆盖。热床温度可用 `bed_temp` 手动覆盖；不覆盖时默认 65 °C，给了 `material` 则按材料映射值。Bambu Studio 切片器内置启动代码在没有覆盖时回退 35 °C（2027-01-02 曾导致 PLA 在 A1 上脱板），Print3D 为其始终补显式床温覆盖。U1 的多工具头与耗材槽配置见 §9.3。

### 8.5 切片常见问题

- **`slice(action="capabilities")` 显示 target 不 ready**：九成是 `machine` / `process` / `filament` 路径写错，或切片器路径不对。先用绝对路径逐个确认文件存在。
- **切片器段错误 / 预设加载失败**：厂商定制版 Orca 可能不兼容无头 CLI；换上游 OrcaSlicer，或把 profile 扁平化（去掉 `inherits`、展开厂商占位符）。
- **切出来超出热床**：`slice(action="plan")` 会检查 bed；先用 `printability_check` 看 bbox，再考虑缩放或换摆放。
- **G-code 是空的 / 没有统计**：看 `slice(action="inspect")` 的 `warnings` 和 job stderr；有些切片器不写 `statistics.json`，层数和耗材会从 G-code 头解析。

---

## 9. 打印机与上机

**已实机验证的机型：Snapmaker U1**（Moonraker，4 工具头，textured PEI）。下面以它为例；其他 Klipper / Moonraker 机器换 `base_url` 和 `model` 即可，多工具头机器再按实际头数配置 `toolheads` 和 `slots`。

### 9.1 配置打印机

`printers` 是数组，每台一个对象。Moonraker / Klipper 示例：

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

也可以用工具写入，不必手改：

```text
printer(action="save", printer_id="u1", adapter="moonraker", base_url="http://192.168.1.50:7125",
             model="Snapmaker U1", toolheads=4, build_plate="textured_pei",
             confirm="SAVE PRINTER u1")
```

`printer(action="save")` 按 `printer_id` upsert，默认 `mode="merge"`：只更新传入字段，未传的 `slots`、`http`、`model`、`enabled` 等保持原值；需要把打印机重置为调用内容时传 `mode="replace"`。`printer(action="remove", printer_id="u1", confirm="REMOVE PRINTER u1")` 删除。工具不再接受 `api_key_env`、`access_code_env`、`password_env` 参数：打印机密钥设 `PRINT3D_PRINTER_<ID>_<ROLE>`（ID 中非字母数字换成 `_` 后转大写，ROLE 为 `API_KEY` / `ACCESS_CODE` / `PASSWORD`），或写进 `secrets.json` 的 `printers.<id>.<role>`；旧字段会被忽略。已有密钥的打印机不能用 `printer(action="save")` 改到另一个 `base_url`（同源才可以）；确需改地址请操作员编辑 `config.json`。

### 9.2 适配器

| 适配器 | 适用 | 说明 |
| --- | --- | --- |
| `moonraker` | Klipper / Snapmaker U1 等 | `/server/files/upload` + `/printer/print/start`；支持配置的 G-code 校准命令和 JSON 校准系数 |
| `octoprint` | OctoPrint | `/api/files/local` + `/api/job` |
| `bambu_lan` | 拓竹 LAN 模式 | 状态/取消走 MQTT/TLS；发送打印经 Bambu Connect 转发移交：`build_3mf` 打包 G-code → 写入切片目录 `*.gcode.3mf` → 打开官方 URL scheme `bambu-connect://import-file?path=…&name=…&version=1.0.0`（新版固件拒绝第三方直连启动命令，Bambu Connect 为官方通道）；未安装 Bambu Connect 时发送被拒并提示安装地址；移交成功的打印记录标注「已移交 Bambu Connect·待打印机执行」；已在 Bambu Lab A1 上完成「切片 → 移交 → Connect 导入 → 发送打印机 → 物理打印」全链真机验证（床温默认 65 °C，动态流量校准与热床调平生效）；`cancel` 与 `flow_calibrate` 未做真机验证，X1 / P1 未验证；`probe_slots` 返回结构化不可用提示（不会崩溃或清空已有槽位表，槽位请用 `printer(action="save")` 维护） |
| `prusalink` | PrusaLink | HTTP Digest；密码用打印机屏幕上的 password，不是 API key |
| `http` | 未知/自研打印机 | 端点、字段路径、状态名全部写在配置里，不用改代码 |

Bambu LAN 需要 `serial`，access code 放 `secrets.json` 的 `printers.<id>.access_code` 或 `PRINT3D_PRINTER_<ID>_ACCESS_CODE`；PrusaLink 的 `username` 默认 `maker`，密码放 `secrets.json` 的 `printers.<id>.password` 或 `PRINT3D_PRINTER_<ID>_PASSWORD`。

Bambu LAN 默认校验 MQTT/TLS 与隐式 FTPS 的证书和主机名。自签名证书可在 `config.json` 的 `printers[].tls_ca_file` 指向 PEM CA 文件，或在可信局域网显式设 `printers[].tls_insecure: true`。这两个是操作员配置，`printer(action="save")` 不能设置或清除。

### 9.3 工具头与耗材槽

- `toolheads` 支持 1–9；多喷头机器按物理工具头编号，单喷头 AMS 按槽位编号。
- `slots` 描述每个槽的 `material` / `color`（`#RRGGBB`）/ `name`；可选的 `toolhead` 字段显式声明槽位属于哪个物理头。
- 切片时传 `printer="u1", slot=1`：自动取该槽材质，生成 `Tn`，材质冲突直接报错。
- `send` 会按 G-code 实际用到的 `Tn` 逐槽核对材质；没有 `slots` 时给 warning，但仍检查 `toolheads` 上限。

### 9.4 上机

```text
printer(action="status", "u1")                       # 必须先确认 idle / 型号
send(slice_id="s_…", printer_id="u1", confirm="PRINT u1 s_…")
send(..., start=false)                     # 只上传，不启动
printer(action="cancel", "u1", confirm="CANCEL PRINT u1")
```

`send` 的前置检查：切片成功、G-code 存在、打印机在线且处于 **idle / ready / standby / operational / finished** 之一（`unknown`、`offline`、`error`、`preparing` 一律拒绝，不再把未知状态当作空闲）、切片目标的 `printer_model` 与打印机 `model` 一致、耗材槽匹配。任一不满足直接拒绝，不做自动重试。打印机 HTTP 客户端不跟随 3xx 重定向，避免把 API Key 或自定义头转给其它源。

默认 `start=true`，上传后立即开始。真实打印是不可逆的物理动作，第一次建议：

1. `send(..., start=false)` 只上传；
2. 在打印机屏幕上确认文件名和预览；
3. 再从屏幕启动，或再次 `send(..., start=true)`。

### 9.5 自动流量校准

`send(..., flow_calibrate=True)` 会在启动前执行打印机配置里的 `flow_calibration.enable_gcode`。例如 Snapmaker U1 配的是：

```text
SET_PRINT_PREFERENCES FLOW_CALIBRATE=1
```

打印机随后在 `PRINT_START` 里跑 `SM_PRINT_FLOW_CALIBRATE`。通用 Klipper 可以换成自己的宏。该命令只能在空闲状态设置，打印中会被固件拒绝；未配置或适配器不支持时会明确报错，不会静默跳过。

`flow_calibration.enable_gcode` / `disable_gcode` 只能由操作员写进 `config.json`（`printer(action="save")` 不能设置或填任意 G-code，保存其它字段时会保留已配置的值）；`flow_calibration.factors_url` 必须与 `base_url` 同源。

多色时按**物理工具头**去重：多工具头机器分别校准用到的头；单喷嘴多色只校准一次。`trim_unused_tools` + `tool_macros` 可以裁掉起始 G-code 里未使用工具头的预热/进料/校准行，但只匹配配置里列出的宏名。

---

## 10. 资产平台（Asset Hub）

对话越攒越多，"上次那个支架叫什么来着"成了主要问题。资产平台把工作区里的模型、参考图、切片和打印记录收进一个 SQLite 索引（`<workspace>/catalog.db`），提供全文检索、状态/标签管理和本地 Web 看板。**磁盘仍是唯一真相**（§4）：索引随时能从 `assets/`、`references/`、`slices/` 和 `jobs/` 重建，删掉 `catalog.db` 不丢任何资产。

### 10.1 索引与自动同步

- 任何写 `asset.json` 的操作（建模、构建、改名、状态、标签……）完成后自动同步索引；索引失败只记日志，不影响主流程。
- `asset_reindex` 全量重建，幂等：坏 manifest 或非法 `asset_id` 跳过并计入 `skipped`，已删除的资产清行；看板启动时也会自动重建一次。
- 索引范围：模型（`assets/`，可写治理）之外，参考图（`references/`）、切片（`slices/`）和打印记录（`jobs/*/job.json` 且 `kind=print.send`）也从磁盘只读派生。派生记录以各自的 `meta.json` / `slice.json` / `job.json` 为准；ID 不匹配、路径越界或状态未知的坏记录跳过并计入 `skipped`。写工具和 `asset_reindex` 都不修改这些来源。
- 关联关系：参考图按 revision 的 `reference` 元数据（`reference_id` 优先，其次 `sha256`）连到模型；切片按 `asset_id` 连模型；打印记录按 `slice_id` 连切片并连到模型；关系可双向查询，只在看板详情抽屉展示，不新增 MCP 工具或参数。
- 出处（provenance）记录 append-only：什么时间、哪个工具、哪次调用动了哪个资产。`asset_status` / `asset_tag` / `asset_rename` 记录各自的工具名；`model_write`、`generate`、`blender_scene`、`mesh_fit`、`model_split` 写入新版本时也记录真实来源工具名。索引功能上线前创建的历史资产可能没有出处记录，属预期降级，不影响检索。
- 全文索引是 FTS5 trigram，覆盖 `asset_id`、名称、标签和 prompt；完整合法的资产 ID 直接走主键精确查找，不足 3 字的查询自动回退 LIKE（只查 ID、名称、标签和 prompt，不扫构建日志等 `meta` 字段），中文按子串匹配。
- 受控写（状态、标签、改名）使用与 `AssetStore` 相同的跨进程文件锁串行读改写，manifest、索引和出处写入保持同一顺序。

### 10.2 MCP 工具

| 工具 | 作用 | 确认串 |
| --- | --- | --- |
| `asset_search` | 全文检索（名称、标签、prompt、`asset_id`，中英文），可按状态、标签过滤，支持排序与游标分页 | 只读 |
| `asset_detail` | 单资产完整记录：实体信息、全部版本（prompt、检查、产物）、出处时间线；传 `compact=true` 可省略构建日志等大字段以节省上下文 | 只读 |
| `asset_list` | 版本列表；带 `tags` / `status` / `cursor` 时走索引，裸调用保持旧返回形状 | 只读 |
| `asset_status` | 设状态：`active`（活跃）/ `archived`（已归档）/ `trashed`（回收站） | `STATUS <id> <status>` |
| `asset_tag` | 替换标签列表（受控词表、自动去重；空列表清空） | `TAG <id> <逗号分隔标签>`；清空为 `TAG <id>` |
| `asset_rename` | 改名（2–41 位小写字母、数字、`-`、`_`） | `RENAME <id> <新名字>` |
| `asset_reindex` | 从磁盘 manifest 全量重建索引 | `REINDEX` |

写工具一律 manifest-first：先写 `asset.json` 再同步索引；确认串逐字符比较，不匹配返回 `confirmation_mismatch` 且不写任何文件。排序取值：`updated_desc`（默认）、`updated_asc`、`name`、`created_desc`；`limit` 1–200，翻页把 `next_cursor` 原样传回。

### 10.3 标签词表

标签用**受控词表**（v1，9 个）：`功能件`、`灯具`、`收纳`、`场景`、`机械`、`无人机`、`桌面`、`测试`、`旧版`。词表外的标签直接拒绝（`invalid_argument`）；扩展词表是有意的代码改动（`catalog_service.TAG_VOCABULARY`），不在运行时开放——防止标签蔓延，保证侧栏过滤一直好用。

### 10.4 本地 Web 看板

```bash
print3d asset serve [--port 8765]                        # 默认 http://127.0.0.1:8765
print3d asset --workspace /path/to/ws serve --port 9000  # --workspace 属于 asset 级
```

- **仅绑定 `127.0.0.1`**：传其他 host 直接拒绝；不要把它转发到局域网或公网。
- **浏览与写动作**：页面以浏览为主，模型详情抽屉提供「导出」与「切片」两个按钮。「导出」打开格式菜单选择 STL、STEP 或 3MF（`POST /api/export`，JSON `{"id": "<asset_id>", "format": "stl|step|3mf"}`，`format` 省略默认 `stl`）：STL 与 STEP 直接复制最新可用版本的 `model.stl` / `model.step`（该版本没有 `model.step` 时菜单中的 STEP 项禁用并提示“当前版本无 STEP 文件”，API 调用则返回 404）；3MF 由服务端用该版本已校验的 STL 现场封装为标准 3MF（`unit="millimeter"`，带 `[Content_Types].xml` 与 `_rels/.rels`，有缓存预览时内嵌 `Metadata/thumbnail.png`，纯标准库 ZIP/XML 实现、不依赖 lxml）。下载响应带 `Content-Type`（`model/stl` / `model/step` / `model/3mf`）、`Content-Disposition`、`X-Export-Revision`、`X-Export-Sha256`。「切片」弹出切片参数设置窗口，通过 `GET /api/slice/options` 读取本机就绪切片目标与各目标当前 process/filament 预设（含 `inherits` 解析）的默认值；窗口内可选择切片目标（显示成型尺寸与切片器）并设置材料（PLA/PETG/ABS 等，选择后自动带入推荐喷嘴与热床温度）、层高、填充密度、填充图案、壁层数、顶层/底层数、喷嘴温度、热床温度与热床板类型——所有参数留空即沿用预设值，输入框占位符显示当前预设值；PrusaSlicer 目标会提示 JSON 参数覆盖不生效。提交走 `POST /api/slice`，JSON `{"id": "<asset_id>", "target": "<可选>", "options": {...}}`（`target` 默认第一个就绪目标；`options` 仅接受 `SliceOptions` 工艺/材料键，拒绝 `asset_id`、`target`、`printer`、`allow_open` 等控制键，参数类型与取值范围在提交任务前同步校验，非法返回 400）。随后页面轮询 `/api/job?id=<job_id>`，完成后自动切到「切片」模块并打开新切片详情，失败时提示原因（参数错误时弹窗保留输入，便于修改后重试）。没有就绪切片目标、模型没有可用 STL 或切片失败时，按钮恢复可点并提示原因。改状态、标签、名字仍走 MCP 工具确认流程（§10.2）；看板的写操作只有导出、切片、发送打印与打印机管理五个 POST 端点（`/api/export`、`/api/slice`、`/api/send`、`/api/printer-save`、`/api/printer-remove`），校验 `Host`、同源 `Origin`（无 `Origin` 的本地脚本调用也接受）与 `Content-Type: application/json`，请求体不超过 64 KiB，不改模型 manifest、状态或标签。
- **打印机管理与发送打印/重打**：顶栏新增「打印机」按钮，打开管理弹窗：列出已配置打印机（协议、型号、地址与在线状态徽章），支持新增、编辑、删除。表单提供 Bambu LAN、Klipper（Moonraker）、OctoPrint、PrusaLink 四种协议，通用 `http` 适配器仍只在 `config.json` 配置；每种协议只收一项凭据——Bambu LAN 访问码（须填序列号）、Moonraker/OctoPrint API key、PrusaLink 密码。凭据值永不回显到页面，列表只显示来源（secrets.json 文件 / 环境变量 / 未配置）；文件凭据以 0600 权限原子合并写入 `secrets.json` 的 `printers.<id>.<role>`，环境变量 `PRINT3D_PRINTER_<ID>_<ROLE>` 优先，凭据来自环境变量时拒绝写入文件凭据；已有文件凭据时，改地址或删除后重加都必须重新输入凭据，避免旧凭据被带往新地址。切片详情抽屉新增「打印」按钮，弹出发送窗口选择打印机并显示各自状态：已知离线时提示「请先连接打印机后再发送」（服务端发送前仍会预检并拒绝），状态未知或检测中不阻塞提交；尚未配置任何打印机时显示提示与「去配置打印机」入口（此时 `POST /api/send` 返回 400）。打印记录抽屉新增「重新打印」：把同一条 G-code 再发一次——跳过幂等标记，但每打印机锁、源模型校验与打印机状态预检照常。发送走 `POST /api/send`（JSON `{"slice_id": "s_…", "printer_id": "…", "force": false}`，重打为 `true`），复用 MCP `printer(action="send")` 的完整实现；任务到终态后看板自动重新索引并打开新打印记录。Bambu LAN 打印机的发送经 Bambu Connect 转发中间件移交（`gcode.3mf` + 官方 URL scheme）：未安装时打印机列表、添加表单与发送弹窗均提示先安装登录，`POST /api/send` 也会拒绝并给出安装指引；移交成功的打印记录在抽屉里标注「已移交 Bambu Connect·待打印机执行」。
- 功能：搜索、按类型（模型 / 参考图 / 切片 / 打印记录）与状态/标签过滤、排序、网格/列表切换、详情抽屉（版本时间线 + 出处 + 关联记录）；模型抽屉可多格式导出或设置参数发起切片（结果进入切片模块）。参考图卡片与抽屉显示原图，由 `/thumb/<reference_id>` 只读返回（只服务索引中的合法参考图记录，拒绝路径穿越与 ID 不匹配）。切片卡片与抽屉显示源模型的缓存缩略图：由 `/thumb/<slice_id>` 只读返回，优先取切片对应 `revision` 的缓存预览，没有则回退源模型最新版本的缓存预览，仍无预览时回退字形占位（看板从不现场渲染）；打印记录卡片使用字形占位，详情展示关键元数据、失败原因和可点击的关联记录。模型缩略图只读最新版本已缓存的预览图（`cache/previews/`，兼容 `print3d preview` 默认命名、MCP `model_preview` 带参数哈希的命名及 Blender 渲染子目录，优先取 iso 视角，不回退旧版本）。仅接受 `Host` 为 `127.0.0.1` 或 `localhost` 的请求（防 DNS rebinding）；页面、API 与 viewer 响应返回 `Cache-Control: no-store`，缩略图返回 `no-cache`，重渲预览后刷新页面即可看到新缩略图。
- **中英文切换与「模型」菜单**：看板右上角顶栏提供「中文 / English」分段切换按钮（纯前端切换，不刷新页面、不改后端数据）。优先读取浏览器 `localStorage`（键 `print3d.dashboard.lang`，隐私模式下读写失败自动回退内存态）；未保存过时按 `navigator.language` 判断——`zh` 开头默认中文，其余默认英文。切换语言即时重译侧栏、状态/标签筛选、排序与视图切换、卡片状态与版本数、详情抽屉（概览/版本时间线/出处/关联/错误）、导出格式菜单、切片参数弹窗（已填写的参数值和弹窗滚动位置均保留，进行中的导出/切片任务完成后按钮文案按当前语言恢复）、打印机管理弹窗（编辑表单已填输入保留）与打印发送弹窗（已选打印机保留）与 toast 提示；同源打开多个看板标签页时通过浏览器 `storage` 事件自动同步语言。左侧「库」菜单首项固定为「模型」（英文 `Models`）对应 `model` 类型，而「状态」筛选中的「全部」（英文 `All`）仍表示全部状态。模型名称、prompt、标签值（受控词表本身为中文）以及后端/切片器返回的错误 `message`/`hint` 与 G-code 字段保持原文，不做机翻。切换语言只改前端展示，所有 `/api/*` 路径与参数不变。
- 看板 API：`/api/search` 支持 `type=model|reference|slice|print`（默认 `model`）及对应 `status` 过滤；`/api/facets` 返回各类型计数 `types` 与所选类型的 `status` 分布；`/api/detail` 返回 `entity`、`provenance` 与 `related`（关联记录摘要，省略 `path` 与构建日志等大字段；模型 `entity.meta` 额外带 `export_formats` 与 `export_revision`）。`GET /api/slice/options`（只读，stale-while-revalidate：过期即返回旧值并由后台单线程重建，启动时预热）返回 `targets`（含 `ready`、`problems`、`overrides_supported`、`defaults`）、`materials`、`infill_patterns`、`build_plates`。非法 `type` 或该类型不支持的 `status` 返回 400 和可用取值提示。浏览端点只支持 GET/HEAD；`POST /api/export`、`POST /api/slice`、`POST /api/send`、`POST /api/printer-save` 与 `POST /api/printer-remove` 是仅有的五个写端点，其余写方法返回 405；`GET /api/printers` 返回已配置打印机与凭据来源（不含凭据值），`GET /api/printer-status?id=<printer_id>` 返回单台实时状态（离线或不可达降级为 `ok: false`、HTTP 200）；`GET /api/job?id=<job_id>` 查询任务状态与结果（轮询到切片或打印任务终态时看板自动重新索引）。
- 启动时自动重建一次索引；轮询到切片或打印任务终态时重新索引，使新切片/打印记录立即出现在对应模块；Ctrl+C 停止（退出时关闭自建的切片任务线程池）。

P2 已把参考图、切片和打印记录接入索引与看板；模型抽屉支持 STL / STEP（如有）/ 3MF 导出与自定义参数切片（结果进入切片模块），切片记录显示源模型缩略图。MCP 工具、参数和确认串保持不变，模型写入路径不变。

---

---

## 11. 配置与密钥

### 11.1 优先级

```text
CLI 参数 > 环境变量 > <workspace>/config.json > 默认值
```

常用环境变量：

| 变量 | 作用 |
| --- | --- |
| `PRINT3D_WORKSPACE` | 工作区路径，默认 `~/.print3d` |
| `PRINT3D_CONFIG` | 显式指定 `config.json` |
| `PRINT3D_TOKEN` | HTTP Bearer token |
| `TRIPO_API_KEY` / `HUNYUAN3D_API_KEY` / `OPENAI_API_KEY` | provider key |

provider key 的解析顺序：`api_key_env` 指定的变量 → `PRINT3D_<ID>_API_KEY` → `<ID>_API_KEY` → `secrets.json`。

打印机凭据不走上面的 provider 解析，也不会回退到 `<ID>_API_KEY`：先看 `PRINT3D_PRINTER_<ID>_<ROLE>`（ID 中非字母数字换成 `_` 后转大写；ROLE 为 `API_KEY` / `ACCESS_CODE` / `PASSWORD`），再看 `secrets.json` 的 `printers.<id>.<role>`。0.8.0 之前打印机对象上的 `api_key_env`、`access_code_env`、`password_env` 字段现在会被忽略。

### 11.2 config.json 结构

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

密钥**不写进 config.json**。`print3d config` 只报告 `has_key`，日志和工具输出会脱敏。

`server.payload_mode` 默认 `"compact"`（同一份 JSON 去掉缩进），可选 `"full"` 保留历史缩进 JSON；工具结果不再额外返回一份重复的 `structuredContent`，解析文本块里的 JSON 即可。它只影响返回给 Agent 的文本体积，JSON 字段不变。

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

`printers` 块可用 `api_key`、`access_code`、`password`；键是 printer id（小写）。

```bash
# macOS / Linux
chmod 600 ~/.print3d/secrets.json
```

```powershell
# Windows：去掉继承，只留你自己、SYSTEM、Administrators
icacls "$env:USERPROFILE\.print3d\secrets.json" /inheritance:r /grant:r `
  "$($env:USERNAME):(F)" "*S-1-5-18:(F)" "*S-1-5-32-544:(F)"
```

macOS / Linux 靠 mode 位，Windows 靠文件 ACL：`print3d` 在 Windows 上启动时会读 DACL，一旦发现 `Everyone` / `Authenticated Users` / `Users` / `Guests` 这类组能读，就发 `secrets_insecure` warning，并提示上面那条 `icacls` 命令。它只检查、不会改你的权限。

**工作区放哪很关键**：默认的 `%USERPROFILE%\.print3d` 从用户目录继承「只有你 + SYSTEM + Administrators」的 ACL，和 `chmod 600` 等效；而放到 `D:\`、`E:\` 这类数据盘时，很多机器给的是 `Authenticated Users: Modify`，同一台机器上的其他用户就能读到 `secrets.json`。要么把工作区留在用户目录，要么按上面的命令收紧。

更推荐把 key 放环境变量，尤其是共享机器和 CI。

### 11.4 多实例

用不同的 `--workspace` / `PRINT3D_WORKSPACE` 隔离资产、任务和配置。两个实例不要共用同一个工作区：任务队列、切片目录和 `config.json` 都会互相踩。

---

## 12. 安全边界

1. **只读工具免费**：`capabilities`、`system_status`、`job_status`、`asset(action="list")`、`asset_list`、`asset_search`、`asset_detail`、`model_show`、`printability_check`、`design_rules`、`orientation_plan`、`route` 不需要确认，并返回 `writes_performed: false`；`model_preview` 只写预览缓存。
2. **写操作要精确确认**：确认串逐字符比较，错了返回 `confirmation_mismatch`，不写任何文件。不要凭印象拼 `confirm`，从 `slice(action="plan")` / 工具返回里复制。
3. **路径沙箱**：除 `image(action="import")` 读取你指定的图片外，用户给的路径都会解析符号链接后校验；逃出工作区返回 `path_outside_workspace`。`asset(action="export")` 的 `out_path` 只能写在 `export` 工具专用的 `exports/` 目录内，不能借它覆盖工作区里的 `config.json` / `secrets.json` 等文件。
4. **脚本策略 + 子进程隔离**：build123d 脚本先过 AST 白名单，再在独立进程组里执行，带 CPU/文件/句柄限额、超时 SIGKILL 和干净环境变量；sculta、FreeCAD 与 `cad.engines` 第三方引擎也按同样的限额执行。bpy 脚本同样先审后跑。静态审查是纵深防御，不是多租户沙箱。Windows 上子进程进 Job Object、超时整棵树终止，但没有 CPU/文件大小/句柄限额——能力以 `capabilities.sandbox` 为准。
5. **下载有上限**：云端模型下载与概念图 URL 下载都只接受 http(s)、限制重定向次数、边下边计数，并在每次重定向后复核目标地址（默认拒绝内网/本机地址；云端模型和图片 provider 各自可显式设置 `providers.cloud.<id>.allow_private=true` / `images.<id>.allow_private=true`）；HTTP 模式用恒时比较 Bearer token。
6. **不开放任意 G-code**：`send` 只接受切片器产物，先检查再上传；不做自动重试。流量校准 G-code 只能由操作员写进 `config.json`，模型只能对已有配置开或关。
7. **密钥不落日志**：只从环境变量或 `secrets.json` 读取，输出统一脱敏。
8. **默认本机**：除显式调用云端生成外，建模、渲染、切片都在本机完成；发送只到你的打印机。

**它不是面向不可信用户的服务。** HTTP 模式不要暴露公网；共享机器上把工作区和 secrets 的权限管好；云端生成会把 prompt/图片发给第三方，敏感内容走本地路径。

`print3d capabilities` 的 `sandbox` 字段就是这台机器实际强制的内容（`wall_clock_timeout`、`tree_kill`、`kill_method`、`cpu_time_limit`、`file_size_limit`、`open_file_limit`）；它对所有建模引擎子进程都适用。Windows 上后三项都是 `false`，这是事实而不是配置项；需要严格配额时把模型构建放到 macOS/Linux 上跑。

---

## 13. 故障排查

所有工具失败都返回统一信封：

```json
{"ok": false, "error": {"code": "…", "message": "…", "hint": "…", "details": {}}}
```

**先读 `error.hint`**，它通常就是下一步。常见错误码：

| code | 含义 | 处理 |
| --- | --- | --- |
| `config_missing` | 没找到 `config.json` | `print3d init`，或检查 `PRINT3D_WORKSPACE` / `--workspace` |
| `config_invalid` | 配置 JSON / 字段不合法 | `print3d config` 看解析结果，按 hint 改字段 |
| `secrets_insecure` | `secrets.json` 权限过宽 | macOS / Linux：`chmod 600 <workspace>/secrets.json`；Windows：`icacls <workspace>\secrets.json /inheritance:r /grant:r "%USERNAME%:(F)"` |
| `path_invalid` | 路径格式不对 | 用绝对路径或工作区内相对路径 |
| `path_outside_workspace` | 路径逃出工作区 | 把文件放进工作区，或改用 `image(action="import")` |
| `not_found` | 资产 / 版本 / 文件不存在 | 先 `asset(action="list")` / `model_show`，确认 id 和 revision |
| `invalid_argument` | 参数缺失或冲突 | 看 `details`，常见是 `size_mm` 与 `max_dimension_mm` 同时给 |
| `confirmation_mismatch` | 确认串不匹配 | 从 `slice(action="plan")` / 返回里复制精确串，注意空格和大小写 |
| `adapter_unknown` / `adapter_unavailable` | 适配器未注册 / 环境不可用 | `capabilities` 看可用项；Blender、Orca 路径是否配好 |
| `job_not_found` | job id 不存在 | `print3d job list` 看最近的 id |
| `job_invalid_state` | 任务状态不允许该操作 | 等任务结束，或重新提交 |
| `internal_error` | 未预期异常 | 看 message 和宿主 MCP 日志；用 `print3d cad run` 复现几何问题 |

### 13.1 症状 → 动作

| 症状 | 优先检查 |
| --- | --- |
| 宿主看不到工具 | 命令是否绝对路径、`args` 是否有 `serve --stdio`、宿主是否重启；先手动跑 `print3d tools` |
| `capabilities` 里 CAD 不可用 | `.venv` 是否装好 build123d；`print3d --version` 与 `capabilities.cad` 的 interpreter |
| 脚本静态审查报错 | 第一行是否 `from build123d import *`；是否用了 `_` 属性、`eval`/`open`/`getattr`；是否 import 了白名单外模块 |
| 构建失败但看不到原因 | 构建返回里有 `stdout` / `stderr` / `exit_code`；先在 `/tmp` 用 `print3d cad run` 复现 |
| `watertight: false` / `boundary_edges > 0` | 有开放壳体或未合并实体；检查布尔、`fillet`、导入网格。先看 `degenerate_triangles`：它不为 0 时判定已经把这些零面积面排除，仍报 `false` 才是真问题 |
| `degenerate_triangles > 0`（`watertight: true`） | 圆角/倒角接缝处的零面积面，不影响打印，不用改脚本 |
| `solids > 1` | 多个不接触实体；用 `union` 合并，或拆成多个资产 |
| 模型不在热床上 | bbox 是否超出 target bed；零件底面是否在 `z=0` |
| 云端 provider 不 ready | key 是否在环境变量 / `secrets.json`；`capabilities.providers.cloud` 的 source |
| 云端生成尺寸不对 | 检查 `scale`；用 `size_mm` 或 `max_dimension_mm` 自动 fit |
| 本地生成任务失败 | 命令是否可执行、占位符是否写对、是否写出 `<outdir>/mesh.stl`；看 job 的 stderr |
| 切片 target 不 ready | 预设路径是否存在、切片器 CLI 是否可执行；`slice(action="capabilities")` 的 details |
| 切片超时 | 加大 `targets.<id>.timeout_s`；复杂模型先用较低层高/减少支撑试切 |
| 切片器崩溃 | 换上游 OrcaSlicer；厂商定制版可能不支持无头 CLI；profile 扁平化 |
| 打印机连不上 | `printer(action="status")` 看错误；`base_url` 是否正确、机器是否在同一网段、防火墙 |
| `send` 拒绝：not idle | 打印机正在打印/暂停/报错；先处理屏幕上的状态 |
| `send` 拒绝：model mismatch | 打印机 `model` 与 target `printer_model` 必须一致 |
| `send` 拒绝：material mismatch | 检查 `slots` 材质；切片时用 `printer` + `slot`，或修正槽配置 |
| HTTP 401 | `Authorization: Bearer`；token 是否与 `PRINT3D_TOKEN` / `secrets.server.token` 一致 |
| viewer 不更新 | `model_view(asset_id, confirm="VIEW <asset_id>")` 重新生成；确认打开的是资产级 `viewer.html` |
| 脚本报奇怪的 `ModuleNotFoundError` | 从干净目录运行；脚本所在目录会进 `sys.path`，可能遮蔽标准库模块 |

### 13.2 日志和现场

- `<workspace>/jobs/<job_id>/job.json`：任务状态、进度、结果、错误；
- `<workspace>/slices/<slice_id>/`：`plate_1.gcode`、`slice.json`、可选 `statistics.json`；
- `<workspace>/assets/<asset_id>/vNNN/`：`model.py`、`model.stl`、`model.step`、`params.json`、reference；
- `<workspace>/logs/`：服务日志（如果配置了）。

排查时先保留 job/资产目录，不要急着删；它们是可复现的证据。

---

## 14. 命令行速查

| 命令 | 作用 |
| --- | --- |
| `print3d init [--workspace DIR] [--force]` | 创建工作区与默认配置 |
| `print3d capabilities` | 能力报告（JSON） |
| `print3d engines [list\|install <name>]` | 查看引擎状态；显式安装或升级 build123d / sculta |
| `print3d status` | 系统状态（JSON） |
| `print3d config` | 生效配置（密钥脱敏） |
| `print3d tools [--tier core\|standard\|all]` | 已注册 MCP 工具（JSON） |
| `print3d serve [--stdio \| --http] [--tier T] [--host H] [--port P]` | 启动 MCP 服务 |
| `print3d install-mcp [--client ID] [--write] [--remove]` | dry-run / 写入客户端 MCP 配置 |
| `print3d bundle [--out FILE]` | 生成 `.mcpb` 归档 |
| `print3d recipe list\|show\|render` | 查看/渲染内置配方 |
| `print3d report <asset_id> [--revision V]` | 写单文件验收报告 `report.html` |
| `print3d skill list\|show\|install` | 查看/安装 Agent skill |
| `print3d job list` / `print3d job show <job_id>` | 查看任务 |
| `print3d cad run <script.py> [--workdir DIR] [--timeout S] [--python PATH]` | 本地执行 build123d 脚本 |
| `print3d image <prompt> --name NAME [--size 1024x1024] [--out PATH]` | 生成概念图 |
| `print3d preview <asset_id> [--revision v001] [--views iso,front] [--out PATH]` | 渲染四视图 |
| `print3d view <asset_id> [--revision v001] [--open]` | 生成/打开交互式 viewer |
| `print3d version` | 版本 |

所有子命令都接受 `--workspace` 和 `--config`；放在子命令后面，例如：

```bash
print3d preview a_20261114T000000Z_abcdef12 --revision v001 --workspace /tmp/ws
```

---

## 15. 常见任务配方

### 15.1 在已有 STEP 上改一个孔

```text
asset_id = model_write(script_with_INPUT_STEP, name="bracket-v2", confirm="WRITE bracket-v2")
→ model_build(asset_id, input="/path/bracket.step", confirm="BUILD <asset_id>")
→ model_preview(asset_id)
→ asset(action="export", asset_id, artifact="step", confirm="EXPORT <asset_id>")
```

脚本里用 `import_step(INPUT_STEP)` 读源文件，改完只导出新版本；原 STEP 不动。

### 15.2 图生 3D 但尺寸必须准确

```text
generate(action="cloud", provider="tripo", image="/path/ref.png", name="shell",
               size_mm=[116, 101, 44], confirm="CLOUD shell")
→ job_status(job_id)
→ printability_check(asset_id, target="u1")
```

`size_mm` 会在下载后自动走同一套 mesh fit，直接落到三轴毫米。没有三轴数据就用 `max_dimension_mm` 等比缩放，再用 `mesh_fit` 微调。

### 15.3 从图片做参考建模

```text
image(action="import", path="/path/sketch.jpg", name="lamp-base", confirm="IMPORT lamp-base")
→ 返回 image_path（工作区内相对路径）
→ model_write(script, reference="<image_path>", confirm="WRITE lamp-base")
→ model_build → model_preview
```

宿主模型看图；你负责在 prompt 里补尺寸和背面结构。

### 15.4 先干跑，再上机

```text
printability_check(asset_id, target="u1")
→ orientation_plan(asset_id, target="u1")
→ slice(action="plan", asset_id, "u1", options={"material": "PLA"})
→ slice(action="run", ..., confirm="SLICE <asset_id> u1")
→ slice(action="inspect", slice_id)
→ printer(action="status", "u1")
→ send(slice_id, printer_id="u1", confirm="PRINT u1 <slice_id>", start=false)   # 只上传
→ send(slice_id, printer_id="u1", confirm="PRINT u1 <slice_id>", start=true)    # 确认后启动
```

### 15.5 只切片，不打印

```text
slice(action="run", ...)
→ slice(action="inspect", slice_id)       # 拿到 slices/<slice_id>/plate_1.gcode
```

G-code 留在工作区，可以自己拷走或让切片器复核。Print3D 不提供任意 G-code 上传，只发送自己切出来的产物。

---

## 16. 升级、备份与卸载

### 16.1 升级

PyPI / `uv tool` 安装：

```bash
uv tool upgrade print3d
```

如果要升到某个精确版本，重新安装并覆盖：

```bash
uv tool install print3d==<new-version> --force
```

用 `uvx` 的配置里，把 `--from print3d==<version>` 改成新版本，然后重启宿主。

源码安装：

```bash
cd Print3D
git pull
uv sync --extra dev --extra cad
uv run python -m pytest -q
```

重启宿主，让它重新拉起 `print3d serve --stdio`。升级后先用 `print3d version` 和 `capabilities()` 确认版本与能力。

### 16.2 备份

需要备份的是：

- `<workspace>/assets/`：模型、脚本、STEP、reference、viewer；
- `<workspace>/config.json`：targets / printers 配置；
- `<workspace>/secrets.json`：key（单独加密保管，不要进 git）；
- `<workspace>/profiles/`：自定义切片预设。

`cache/` 和 `jobs/` 可以重建或丢弃；`slices/` 里的 G-code 视需要保留。

### 16.3 卸载

```bash
# PyPI / uv tool 安装
uv tool uninstall print3d

# 源码安装：删掉仓库和虚拟环境
rm -rf /path/to/Print3D

# 工作区（确认不再需要资产后再删）
rm -rf ~/.print3d
```

`uvx` 不会全局安装，通常只需删掉宿主配置；要清缓存可用 `uv cache clean print3d`。

如果 key 曾进入过共享环境或日志，去 provider 控制台**轮换**，删文件不算处置。

---

## 17. 更多文档

- [README](../README.md) —— 项目概览、功能、0.4.2 更新、0.3.0/0.2.0 历史与致谢
- [NOTICE](../NOTICE) —— 参考项目的署名、版权与完整 MIT 许可文本
- [Manual (English)](MANUAL.en.md) —— 本手册的英文版

---

## 18. Agent 集成与 P2 能力

> 本章描述 0.4.2 新增的 Agent 集成能力；0.3.0 及更早版本没有这些命令。

### 18.1 MCP resources

resources 是只读 JSON，适合让 Agent 在调用工具前先看现场：

| URI | 内容 |
| --- | --- |
| `print3d://printers` | 配置里的打印机、适配器、工具头、耗材槽；不联网探测 |
| `print3d://assets` | 最近 20 个资产及最新 revision（按需读取，避免一次灌入过多上下文） |
| `print3d://assets/{asset_id}` | 单个资产的 manifest、revision、spec、viewer 路径 |
| `print3d://jobs/{job_id}` | 单个异步任务的状态、进度、结果 |
| `print3d://capabilities` | `capabilities` 工具的报告，便于快速判断环境 |

资源不包含 API key；`print3d://printers` 只读配置，不会连接打印机。读取资产或任务时使用经过校验的 id，未知 id 返回 MCP 错误而不是空对象。

### 18.2 prompts

四个提示词把固定流程写进宿主：

- `design_part(description, dimensions, material, printer)`：从需求到 `model_write → model_build → model_measure → model_validate → slice(action="plan")`。
- `review_print(asset_id, revision, target)`：先看 spec 和测量，再决定是否切片。
- `repair_print(asset_id, issue)`：把一次失败归因到一个可测量的改动，而不是重写。
- `choose_recipe(requirement)`：在 bracket / spacer / enclosure / adapter_bushing / calibration（build123d）与 knob / cable_clip / rounded_tray（Blender）中选起点。

提示词只是文本，不会替 Agent 调用工具；真正的约束仍在工具参数和确认串上。

### 18.3 工具分层

```bash
print3d tools --tier core
print3d serve --stdio --tier core
```

- `core`（14 个）：建模、测量、可打印性、切片 dry-run/run、打印机状态与 `send`，适合“只做零件”的宿主。
- `standard`（31 个）：在 core 上加资产、资产检索与详情（`asset_list`、`asset_search`、`asset_detail`）、预览、工程图、diff、likeness、配方、路线判断（`route`）、切片检查、打印机配置、`blender_scene`、`model_assembly`、`model_split`。
- `all`（41 个）：完整工具面（默认），额外包含 `generate`、`mesh_fit`、4 个 3MF 网格编辑工具与资产治理工具（`asset_reindex`、`asset_rename`、`asset_status`、`asset_tag`）。

以上计数为 1.1.0（main 分支）口径：14 / 31 / 41；0.9.1 发布版为 14 / 28 / 34。

工具面按动词分组：`printer`、`slice`、`asset`、`recipe`、`image`、`generate`、`blender_scene` 用 `action=` 分派，参数 schema 更小。旧名（如 `printer_save`、`slice_run`、`blender_run`）在 0.5.0 已移除：不注册、不列出、调用即 unknown tool；请使用分组工具。

优先级：`--tier` > `PRINT3D_TOOL_TIER` > `config.server.tool_tier` > `all`。被过滤的工具不会出现在 `list_tools`，调用会得到 unknown tool；需要完整能力时不要设 core。

### 18.4 自动配置客户端（install-mcp）

```bash
# 1) 先看会改哪些文件，不写盘
print3d install-mcp

# 2) 只写一个客户端
print3d install-mcp --client cursor --write

# 3) 预览/回滚
print3d install-mcp --client cursor --remove
print3d install-mcp --client cursor --remove --write

# 自定义路径（测试或多实例）
print3d install-mcp --client claude-desktop --path /tmp/claude.json --write

# Codex 写 ~/.codex/config.toml，只动 [mcp_servers.print3d]
print3d install-mcp --client codex --write
```

支持 `claude-desktop`、`cursor`、`gemini`、`windsurf`、`claude-code`、`codex`。写入前会在同目录生成 `*.print3d-backup-<UTC>`；只合并 `mcpServers.print3d`（Codex 为 TOML 的 `[mcp_servers.print3d]`），不碰其它条目。已有不同 `print3d` 条目时默认拒绝，确需替换加 `--force`。

命令使用当前 `print3d` 可执行文件的绝对路径（`shutil.which`），参数是 `serve --stdio`；如果宿主找不到 `uvx` 或 Python，先按 §2.1 把 `command` 改成绝对路径。

### 18.5 `.mcpb` 与 Docker

```bash
print3d bundle --out dist/print3d.mcpb
```

`.mcpb` 是 zip：`manifest.json` + `pyproject.toml` + `src/`（含 skill），不含测试和缓存。manifest 声明 Python 入口和 `PYTHONPATH`；**它不是自带解释器的二进制**，宿主仍需 Python 3.11+ 和依赖。

```bash
docker build -t print3d .
docker run -i --rm -v print3d-data:/data print3d
```

镜像基于 `python:3.12-slim`，装 `.[cad]`，以 uid 10001 非 root 运行，工作区在 `/data`。镜像内**没有** OrcaSlicer / PrusaSlicer / Bambu Studio / Blender，也没有打印机网络；真实切片要在宿主机上跑，或基于此镜像自行安装切片器并挂载配置。

### 18.6 配方与 skill

```bash
print3d recipe list
print3d recipe show bracket
print3d recipe render bracket --params '{"length": 80, "hole_d": 4}'
print3d skill install print3d-design --dest ~/.dsh/skills
print3d skill install print3d-blender --dest ~/.dsh/skills
```

`recipe render` 只返回脚本、spec v2 和静态检查，不写资产；结果里的 `engine` 说明下一步交给谁：`cad` 脚本走 `model_write`，`blender` 脚本走 `blender_scene(action="build")`，之后才产生 revision。参数未知、为负或几何上不成立时直接拒绝。skill 是给 Agent 的流程说明，不包含可执行代码。`print3d-blender` 覆盖 bpy 脚本约定、渲染/回退/attach 与证据边界。

### 18.7 PrusaSlicer 与 Bambu Studio

在 target 里把 `slicer` 改成对应适配器：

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

- `prusaslicer`：使用 `--load` 逐文件加载 `.ini`，`--export-gcode --output` 产出 G-code；JSON 的 process/material 覆盖不适用，传了会 warning。`.ini` 必须是 PrusaSlicer 完整导出的配置；CLI 的 `--printer-profile` 不可靠，床尺寸以 `.ini` 的 `bed_shape` 为准，`slice(action="plan")` 的 `bed_mm` 显示解析结果。
- `bambustudio`：使用 Orca 兼容的 `--load-settings/--load-filaments/--slice`；预设仍是 JSON。
- `orca`：行为不变。
- `slice(action="capabilities")` 会按每个 target 的 `slicer` 找二进制、probe `--help`、检查 profiles；找不到时 `ready: false`，不会静默回退到 Orca。
