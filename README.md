<div align="center">

# Print3D

<!-- mcp-name: io.github.ThinkArtWork/print3d -->

**自托管 3D 打印 MCP 服务 —— 从一句话到真正打印出来的零件。**

> 与同名项目 [mfranzon/print3d](https://github.com/mfranzon/print3d)（Hermes Agent 插件）不是同一个项目：本项目是独立 MCP 服务，覆盖参数化建模、切片与真机打印。

> **0.4.2 已发布（2026-12-07，PyPI + GitHub Releases）。** 下方 `uvx` 安装命令可直接使用；0.4.1 从未公开发布，版本历史见「[版本与历史下载](#版本与历史下载)」。

[![PyPI 版本](https://img.shields.io/pypi/v/Print3D?label=PyPI)](https://pypi.org/project/Print3D/)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](https://github.com/ThinkArtWork/Print3D/blob/main/LICENSE)
[![ThinkArtWork/Print3D MCP server](https://glama.ai/mcp/servers/ThinkArtWork/Print3D/badges/score.svg)](https://glama.ai/mcp/servers/ThinkArtWork/Print3D)

macOS / Linux / Windows · [使用手册](https://github.com/ThinkArtWork/Print3D/blob/main/docs/MANUAL.md) · [English](https://github.com/ThinkArtWork/Print3D/blob/main/README.en.md)

</div>

> **已发布到 [PyPI](https://pypi.org/project/Print3D/)。** 无需克隆仓库，可直接使用 `uvx` 运行；详见[安装](https://github.com/ThinkArtWork/Print3D/blob/main/README.md#安装)。

![120 × 80 × 22 mm 三格收纳盘](https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/parts-tray.png)

<p align="center"><sub>120 × 80 × 22 mm 三格收纳盘 · build123d 脚本生成 · <code>model_preview</code> 渲染</sub></p>

## 功能

| 能力 | 说明 |
| --- | --- |
| **参数化建模** | 用 build123d 写脚本，输出 STL + STEP，返回水密性、壁厚、包围盒等真实几何检查 |
| **多种输入** | 文字直接建模（默认，不需要图片）、概念图、参考图/草图、STL/GLB/OBJ、STEP、Blender bpy 脚本 |
| **模型生成** | 云端：腾讯混元 3D（`hunyuan`）、Tripo AI（`tripo`）；本地部署：`generate_local`；本机 Blender：`blender_scene` 执行 bpy 脚本生成 mesh，并出 Cycles 四视图与 `.blend` |
| **资产与版本** | 每个资产保留多个 revision、脚本、参考图和检查结果；四视图 PNG 和可旋转的 HTML 查看器 |
| **证据与验证** | 可选 spec（v2）记录命名尺寸、孔/壁厚特征、公差和来源，STL/STEP 实测并给出 pass/fail；`model_measure` 量孔/壁厚/间隙，`model_diff` 比版本，`model_fit` 量两 revision 的间隙/干涉/孔轴配合；单视图 mask 轮廓比对（advisory）与 overlay，不依赖视觉模型 |
| **工程图** | 从 STEP 投影第三角四视图，导出 SVG / DXF，带隐藏线 |
| **可打印性** | 水密性、悬垂、支撑体积、薄壁、热床接触、0–100 评分，以及 24 向摆放排序 |
| **切片** | OrcaSlicer / PrusaSlicer / Bambu Studio 适配；可覆盖层高、填充、墙数、温度、流量、压力提前、线宽、风扇 |
| **打印** | Moonraker/Klipper、OctoPrint、Bambu LAN、PrusaLink、通用 HTTP；支持多工具头和多材料槽 |
| **安全** | 工作区路径沙箱、脚本静态审查 + 子进程资源限额、写操作确认串、密钥脱敏 |

## 0.4.2 更新

2026-12-07 发布。0.4.2 把 Print3D 从“单次工具调用”推进到“可集成的 Agent 服务”：资源与提示词、客户端自动配置、配方/技能包、可分层工具面，以及 PrusaSlicer / Bambu Studio 适配。

- **MCP resources / prompts**：只读资源 `print3d://printers`、`print3d://assets`、`print3d://assets/{id}`、`print3d://jobs/{id}`、`print3d://capabilities`；`design_part`、`review_print`、`repair_print`、`choose_recipe` 四个提示词把流程写进宿主。
- **工具分层**：`core`（12 个）只暴露“建模→测量→切片→打印”短链路，`standard`（26 个）增加检查/配方/资产/Blender 工具，`all`（28 个）保持完整面；`printer`、`slice`、`asset`、`recipe`、`image`、`generate`、`blender_scene` 按 `action=` 分组，旧名仍可调用但不再列出；`--tier` > `PRINT3D_TOOL_TIER` > `config.server.tool_tier`。
- **客户端与分发**：`print3d install-mcp` 自动配置 Claude Desktop / Cursor / Gemini CLI / Windsurf / Claude Code / Codex（默认 dry-run、写前备份、可 `--remove`）；`print3d bundle` 生成 `.mcpb`；提供非 root Dockerfile。
- **配方 / skill**：五个内置配方（bracket / spacer / enclosure / adapter_bushing / calibration），`recipe_render` 返回可审阅脚本 + spec v2；`print3d-design` 与 `print3d-blender` skill 可安装到 Agent 的 skills 目录。
- **切片器**：`targets.<name>.slicer` 支持 `prusaslicer`（`--load` + `--export-gcode`）和 `bambustudio`（Orca 兼容 CLI）；Prusa `.ini` 的覆盖参数只给警告。
- **床尺寸解析**：Bambu JSON 预设沿 `inherits` 合并父级，Prusa 读 `.ini` 的 `bed_shape`；A1 256×256、MK4 250×210 已回归。Prusa 必须使用完整导出的 `.ini`（CLI 的 `--printer-profile` 不可靠），`slice_plan` 会显示解析后的 `bed_mm`。
- **验证**：本地全量测试与 ruff 通过；PrusaSlicer 2.9.7 与 Bambu Studio 02.09.02.62 真实二进制各跑通 `slice_plan`/`slice_run`；Docker 镜像构建并在容器内验证 `version` 与 `tools --tier core`；Windows 10/11 x64 回归 488 passed / 0 failed（含 GUI attach 正负路径）；完整变更见 [v0.4.2 Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.4.2)。

边界：Prusa/Bambu 适配已用真实二进制跑通切片，但尚未在真实打印机上打印；Bambu 走 Orca 兼容 CLI，不是原生网络协议；`.mcpb` 不是自带解释器的二进制；Docker 镜像内不含切片器/Blender/打印机网络。

## Agent 集成（0.4.2）

- **MCP resources / prompts**：只读资源 `print3d://printers`、`print3d://assets`、`print3d://assets/{id}`、`print3d://jobs/{id}`、`print3d://capabilities`；内置 `design_part`、`review_print`、`repair_print`、`choose_recipe` 四个提示词，把“先测量、再切片、后打印”的流程直接交给 Agent。
- **工具分层**：`print3d serve --stdio --tier core` 只暴露“建模→测量→切片→打印”的短链路；`--tier standard` 增加检查/配方/资产工具；默认 `all` 保持完整工具面。也可用 `PRINT3D_TOOL_TIER` 或 `config.server.tool_tier`。
- **一键接客户端**：`print3d install-mcp` 先 dry-run 列出 Claude Desktop、Cursor、Gemini CLI、Windsurf、Claude Code、Codex 的配置路径；加 `--client cursor --write` 才写入，写前备份、只合并 `print3d` 条目，`--remove` 可撤销。
- **`.mcpb` 与 Docker**：`print3d bundle` 生成带 manifest 的 `.mcpb`；`docker build -t print3d .` 构建无密钥、非 root 的镜像（镜像内不含切片器，需挂载工作区并指向宿主机切片器）。
- **配方与技能包**：`print3d recipe render bracket --params '{"length": 80}'` 输出可审阅的 build123d 脚本和 spec v2；`print3d skill install print3d-design --dest ~/.dsh/skills` 安装配套 Agent skill。
- **切片器**：目标是 OrcaSlicer 时保持原行为；`targets.<name>.slicer` 设为 `prusaslicer` 或 `bambustudio` 时，分别使用 `--load/--export-gcode` 或 Orca 兼容 CLI。Prusa 的 `.ini` 不支持 JSON 覆盖，覆盖参数会给出警告。

安装与逐项示例见 [MANUAL §17](docs/MANUAL.md#17-agent-集成与-p2-能力)。

## 历史版本

已发布版本使用独立 tag 与 GitHub Release，不覆盖、不移动；固定版本时用精确版本号安装。

| 版本 | 发布 | 安装 | 说明 |
| --- | --- | --- | --- |
| 0.3.0 | 2026-12-06 | `print3d==0.3.0`、`print3d[cad]==0.3.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.3.0) |
| 0.2.0 | 2026-12-01 | `print3d[cad]==0.2.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.2.0) |
| 0.1.1 | — | `print3d[cad]==0.1.1` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.1.1) |

## 安装

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)；支持 macOS、Linux、Windows 10/11 x64。推荐从 [PyPI](https://pypi.org/project/Print3D/) 安装，不需要 clone 仓库。

### 推荐：uvx

```bash
uvx --python 3.11 --from "print3d[cad]==0.4.2" print3d init
uvx --python 3.11 --from "print3d[cad]==0.4.2" print3d capabilities
uvx --python 3.11 --from "print3d[cad]==0.4.2" print3d doctor
```

只做切片/打印时，把上面的 `print3d[cad]` 换成 `print3d`，可省掉约 250 MB 的 CAD 依赖。

`uvx` 在隔离环境运行，不会全局安装。首次启动要下载 Python/CAD 依赖（约 250 MB），可能超过某些客户端的默认超时；可以先用 `uv tool install "print3d[cad]==0.4.2"` 预热，然后把 `command` 改成 `print3d`。

### 备选：npx

已安装 Node 18+ 时可用 npm 启动器（内部回退到同一个 `print3d==0.4.2`）：

```bash
npx -y print3d-mcp init
npx -y print3d-mcp doctor
```

MCP 客户端把 `command` 设为 `npx`、`args` 设为 `["-y", "print3d-mcp", "serve", "--stdio"]`。npm 包默认不带 CAD 依赖；需要建模时设 `PRINT3D_SPEC="print3d[cad]==0.4.2"`。

从 0.3.0 起，PyPI 包拆成核心与 CAD 扩展：`print3d` 只装 MCP 服务、切片和打印控制，`print3d[cad]` 额外装 build123d/OCP（约 250 MB）用于参数化建模。源码开发用 `uv sync --extra dev --extra cad`；只做切片/打印可省略 `cad`，`model_build` 会返回 `cad_extra_missing` 并给出安装命令。安装后先跑 `print3d doctor` 自检。

把 Print3D 加到 Agent（DSH、Claude Desktop、Codex、WorkBuddy、Trae 等）：

```json
{
  "mcpServers": {
    "print3d": {
      "command": "uvx",
      "args": ["--python", "3.11", "--from", "print3d[cad]==0.4.2", "print3d", "serve", "--stdio"]
    }
  }
}
```

`command` 必须能被 Agent 找到：放在 PATH 上，或写绝对路径（Windows 用 `uvx.exe`）。从 GUI 启动的 Agent 可能没有 `~/.local/bin`，这时用 `command -v uvx` 的结果。若改用 `uv tool install`，把 `command` 换成 `print3d`，`args` 换成 `["serve", "--stdio"]`。

本地建模、预览和导出不需要任何 API key；只有使用概念图、云端生成等功能时需要你预先开通相应的付费账号：

```bash
export TRIPO_API_KEY=...          # Tripo AI
export HUNYUAN3D_API_KEY=...      # 腾讯混元 3D
export OPENAI_API_KEY=...         # 概念图 / images provider
```

本地部署模型不需要云端 key，在 `providers.local` 里配置命令即可。Agent 接入、HTTP 模式、密钥管理和排错见[使用手册](https://github.com/ThinkArtWork/Print3D/blob/main/docs/MANUAL.md)。

### 交给 Agent 安装（推荐新手）

不用自己逐条敲命令。复制下面这段（GitHub 代码块右上角有复制按钮）交给能执行命令的 Agent：

```text
你是我的安装助手。请在这台 macOS / Linux / Windows 机器上安装 Print3D MCP 服务：

仓库：https://github.com/ThinkArtWork/Print3D
依赖：Python 3.11+、uv；源码安装另需 git。

1. 检查系统和依赖；缺 uv 就按官方方式安装；Python 版本不够就告诉我，不要擅自改系统 Python。
2. 运行 uvx --python 3.11 --from "print3d[cad]==0.4.2" print3d init。
3. 运行 print3d doctor 和 print3d capabilities（源码安装用 uv run），报告 CAD、渲染、切片器、打印机状态。
4. 检查 OrcaSlicer 和 Blender 是否安装；缺失只报告，不要自动下载大文件。
5. 根据我的 Agent（DSH / Claude Desktop / Codex / WorkBuddy / Trae）生成 stdio 配置，优先用 uvx；如果 GUI 找不到 uvx，用 command -v uvx 的绝对路径。写入前先给我确认。
6. 不要索要 API key，核心功能不需要。最后给我一条测试提示词。
```

### 从源码安装（开发）

```bash
git clone https://github.com/ThinkArtWork/Print3D.git
cd Print3D
uv sync --extra dev --extra cad
uv run print3d init
```

Windows 用同一套命令，只是入口在 `.venv\Scripts\`（PowerShell）：

```powershell
git clone https://github.com/ThinkArtWork/Print3D.git
cd Print3D
uv sync --extra dev --extra cad
.\.venv\Scripts\print3d.exe init
```

`print3d init` 会创建 `~/.print3d/` 工作区（Windows 上是 `%USERPROFILE%\.print3d`）。源码方式下，Agent 配置的 `command` 指向仓库虚拟环境里的可执行文件：

```json
{
  "mcpServers": {
    "print3d": {
      "command": "/绝对路径/Print3D/.venv/bin/print3d",
      "args": ["serve", "--stdio"]
    }
  }
}
```

`command` 必须能被 Agent 找到，且不能含 `~`；Windows 换成 `.venv\Scripts\print3d.exe` 的绝对路径，JSON 里的反斜杠要写成 `\\`。源码安装仅用于开发，普通用户优先用上面的 `uvx`。


## 版本与历史下载

0.4.2 已发布（2026-12-07）：wheel、sdist 与 npm tarball 随 Release 提供。历史版本见上表。

## 支持什么

- **输入**：一句话/尺寸约束、概念图、参考图与手绘草图、现有 STL/GLB/OBJ、STEP 文件、Blender bpy 脚本。
- **建模与生成**：build123d 参数化 CAD；腾讯混元 3D、Tripo AI 云端生成；TripoSR、Hunyuan3D、ComfyUI 等本地部署模型（只要能写出 STL）；本机 Blender 通过 `blender_scene` 执行 bpy 脚本生成 mesh（Blender 4.2+，附带 Cycles 四视图、可选的尺寸/可打印性证据、`scene.blend`、`facts.json`，以及可选的 GUI attach 与版本回退）。
- **复杂造型**：有机雕刻、角色和复杂曲面可走 Blender bpy（`blender_scene`）或 mesh（`mesh_fit`）路径；这类工作流比参数化建模更复杂，效果取决于 Agent 和 Blender 脚本。
- **资产能力**：版本管理、四视图预览、交互式 HTML 查看器、SVG/DXF 工程图、STL/STEP/脚本导出。
- **证据与验证**：spec 命名尺寸/公差/来源、孔与壁厚特征，STL/STEP 实测报告；`model_validate` 逐项判定；`model_measure` 量孔/壁厚/平面间隙；`model_diff` 比版本；`model_likeness` 单视图 IoU、overlay 和姿态诊断（advisory）。二维 bbox 不代替孔位、壁厚和装配测量。
- **可打印性**：水密性与开放边检查、悬垂与支撑估计、薄壁检查、热床接触、摆放评分和 24 向排序。
- **切片与打印**：OrcaSlicer / PrusaSlicer / Bambu Studio；Moonraker/Klipper（含 Snapmaker U1 实机验证）、OctoPrint、Bambu LAN、PrusaLink、通用 HTTP；多工具头/多材料槽。
- **平台与 Agent**：macOS、Linux、Windows 10/11 x64；Python 3.11+；MCP stdio 与 streamable HTTP；DSH、Claude Desktop、Claude Code、Codex、WorkBuddy、Trae 等 Agent。

## 尚未实现

- **自带大模型或聊天界面**：Print3D 是 MCP server，理解需求、写脚本、看图由 Agent 完成。
- **托管的云端建模平台**：它是单用户、自托管服务；HTTP 模式不应直接暴露到公网。

## ⚠️注意

- **不保证打印成功**：几何检查和可打印性评分是决策辅助，不是结构仿真或认证。
- **Windows 的隔离强度**：Windows 没有 POSIX `rlimit` 的等价物，生成代码只受墙钟超时和进程树终止约束；macOS / Linux 上还有 CPU 时间、文件大小和句柄数限额。`print3d capabilities` 的 `sandbox` 字段会如实报告这台机器能做什么。
- **Bambu LAN / PrusaLink 的真机验证**：适配器已有模拟测试，但尚未在对应硬件上完整验证；目前完成真机验证的硬件是 Snapmaker U1。
- **正式发行版**：项目仍是 Alpha；最新发布为 `0.4.2`，可用上面的 `uvx` 固定版本安装。Alpha 版本之间可能有破坏性变更，升级前请看 Release notes。

## 致谢

0.2.0 的尺寸证据、轮廓比对和证据化验收设计参考了 [mfranzon/print3d](https://github.com/mfranzon/print3d)（MIT），参考版本为 [`3926182`](https://github.com/mfranzon/print3d/tree/392618250977311771607bb3dd854aa89cdae1bf)。感谢原作者开源这些机制；相关版权与完整许可文本见 [NOTICE](NOTICE)。

## License

MIT © 2026 ThinkArtWork。第三方参考与许可声明见 [NOTICE](NOTICE)。
