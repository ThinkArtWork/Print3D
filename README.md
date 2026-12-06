<div align="center">

# Print3D

<!-- mcp-name: io.github.ThinkArtWork/print3d -->

**自托管 3D 打印 MCP 服务 —— 从一句话到真正打印出来的零件。**

> 与同名项目 [mfranzon/print3d](https://github.com/mfranzon/print3d)（Hermes Agent 插件）不是同一个项目：本项目是独立 MCP 服务，覆盖参数化建模、切片与真机打印。

[![PyPI 版本](https://img.shields.io/pypi/v/Print3D?label=PyPI)](https://pypi.org/project/Print3D/)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](https://github.com/ThinkArtWork/Print3D/blob/main/LICENSE)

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
| **模型生成** | 云端：腾讯混元 3D（`hunyuan`）、Tripo AI（`tripo`）；本地部署：`generate_local`；本机 Blender：`blender_run` 执行 bpy 脚本生成 mesh |
| **资产与版本** | 每个资产保留多个 revision、脚本、参考图和检查结果；四视图 PNG 和可旋转的 HTML 查看器 |
| **证据与验证** | 可选 spec（v2）记录命名尺寸、孔/壁厚特征、公差和来源，STL/STEP 实测并给出 pass/fail；`model_measure` 量孔/壁厚/间隙，`model_diff` 比版本；单视图 mask 轮廓比对（advisory）与 overlay，不依赖视觉模型 |
| **工程图** | 从 STEP 投影第三角四视图，导出 SVG / DXF，带隐藏线 |
| **可打印性** | 水密性、悬垂、支撑体积、薄壁、热床接触、0–100 评分，以及 24 向摆放排序 |
| **切片** | 调用 OrcaSlicer CLI，可覆盖层高、填充、墙数、温度、流量、压力提前、线宽、风扇 |
| **打印** | Moonraker/Klipper、OctoPrint、Bambu LAN、PrusaLink、通用 HTTP；支持多工具头和多材料槽 |
| **安全** | 工作区路径沙箱、脚本静态审查 + 子进程资源限额、写操作确认串、密钥脱敏 |

## 0.3.0 更新

2026-12-06 发布。0.3.0 把“生成完的模型”推进到“可测、可验收、可安全打印”，并把安装拆成核心与 CAD 扩展；旧配置、旧资产和旧调用无需迁移。

- **轻量核心**：`print3d` 不再强制安装 build123d/OCP；需要建模时装 `print3d[cad]`（约 250 MB），只切片/打印可以省掉。`model_build` 缺 CAD 时返回 `cad_extra_missing` 和可直接执行的安装命令。
- **`print3d doctor`**：一条命令检查 Python、工作区、配置、密钥权限、CAD/Blender、切片器与打印机目标，输出 `pass` / `warn` / `fail` 和修复建议。
- **可测量的特征（spec v2）**：spec 新增 `features`，支持孔（直径与数量）和最小壁厚；v1 spec 自动升级，旧资产不受影响。
- **`model_measure`**：从 STEP 实测孔（直径/深度/轴向位置/通孔估计）和平面间隙，从 STL 射线采样壁厚 p5；没有 STEP 时明确返回 `available=false`，不猜。
- **`model_diff`**：比较两个 revision 的 bbox、体积、增材/减材和采样表面距离，用来回答“改了一版有没有碰到别处”。
- **打印安全**：`send` 增加打印机级文件锁、幂等键（同一 slice 重复调用不会重复启动）和上传前二次状态检查；G-code 变化会拒绝发送。
- **工具注解**：所有工具带 `readOnly` / `destructive` / `idempotent` / `openWorld` 提示，Agent 可以据此决定是否先确认。
- **验证**：本地全量测试、黄金件/负样本 benchmark 和 wheel 元数据检查通过；完整变更见 [v0.3.0 Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.3.0)。

边界：孔来自 STEP 圆柱面，倒角、沉孔或非圆柱孔可能多计；壁厚是射线采样的 p5，不是 GD&T；`model_diff` 是采样距离，不是 CAD 偏差。需要配合/干涉判断时仍要人工复核或做装配检查。

## 0.2.0 更新

2026-12-01 发布。0.2.0 聚焦“图片/参考图 → 可验证尺寸”，不替换原有 CAD、STEP、切片和打印流程；现有调用和旧资产无需迁移。

- **版本化证据**：`model_write` 可接收 `spec` / `spec_path` 与可选 `mask`；标准化后的 `spec.json` 和 mask 会随 revision 保存，并记录 SHA-256。
- **实测尺寸**：`model_validate` 从生成的 STL 测量包围盒、各轴尺寸和体积，按命名尺寸、公差和来源逐项给出 `pass` / `warn` / `needs_evidence` / `fail`；不把脚本自报的 PARAMS 当作实测。
- **构建反馈**：`model_build` 在有 spec 时自动附带 validation，并明确还缺哪些证据；构建成功不等于验收通过。
- **轮廓比对**：`model_likeness` 用单视图 mask 计算 IoU，支持物理尺度、裁剪提示、镜像/90° 姿态诊断和 overlay；始终 advisory，不阻断原有切片/打印。
- **任务分级**：spec 的 profile 区分概念造型、照片平面复刻、有机参考、参数化件和装配件；报告区分尺寸结论与 `complete` / `remaining_evidence`。
- **文档与验证**：中英手册增加 spec、测量语义和 likeness 边界；通过本地全量测试、真实 build123d 端到端和 Windows 11 x64 验收。

边界：自动测量目前只覆盖包围盒、轴向尺寸和体积，不替代孔位、壁厚、内部特征和装配配合；照片比例/轮廓仍需人工提供；IoU 是二维视图证据，不是 3D 真值。完整说明见 [v0.2.0 Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.2.0)。

## 安装

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)；支持 macOS、Linux、Windows 10/11 x64。推荐从 [PyPI](https://pypi.org/project/Print3D/) 安装，不需要 clone 仓库。

### 推荐：uvx

```bash
uvx --python 3.11 --from "print3d[cad]==0.3.0" print3d init
uvx --python 3.11 --from "print3d[cad]==0.3.0" print3d capabilities
uvx --python 3.11 --from "print3d[cad]==0.3.0" print3d doctor
```

只做切片/打印时，把上面的 `print3d[cad]` 换成 `print3d`，可省掉约 250 MB 的 CAD 依赖。

`uvx` 在隔离环境运行，不会全局安装。首次启动要下载 Python/CAD 依赖（约 250 MB），可能超过某些客户端的默认超时；可以先用 `uv tool install "print3d[cad]==0.3.0"` 预热，然后把 `command` 改成 `print3d`。

从 0.3.0 起，PyPI 包拆成核心与 CAD 扩展：`print3d` 只装 MCP 服务、切片和打印控制，`print3d[cad]` 额外装 build123d/OCP（约 250 MB）用于参数化建模。源码开发用 `uv sync --extra dev --extra cad`；只做切片/打印可省略 `cad`，`model_build` 会返回 `cad_extra_missing` 并给出安装命令。安装后先跑 `print3d doctor` 自检。

把 Print3D 加到 Agent（DSH、Claude Desktop、Codex、WorkBuddy、Trae 等）：

```json
{
  "mcpServers": {
    "print3d": {
      "command": "uvx",
      "args": ["--python", "3.11", "--from", "print3d[cad]==0.3.0", "print3d", "serve", "--stdio"]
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
2. 运行 uvx --python 3.11 --from "print3d[cad]==0.3.0" print3d init。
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

每次发布使用独立的 Git tag 和 GitHub Release，已发布版本不覆盖、不移动。最新 0.3.0 的更新说明及 wheel、sdist、npm tarball 见 [v0.3.0 Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.3.0)；PyPI、npm DSH bundle `print3d-mcp@0.3.0` 和 MCP Registry 条目也均为 0.3.0。当前源码版本是 0.3.0；之前的 0.2.0 与 0.1.1 仍可在 [Releases](https://github.com/ThinkArtWork/Print3D/releases) 下载。需要固定版本时，请使用精确版本号安装。

## 支持什么

- **输入**：一句话/尺寸约束、概念图、参考图与手绘草图、现有 STL/GLB/OBJ、STEP 文件、Blender bpy 脚本。
- **建模与生成**：build123d 参数化 CAD；腾讯混元 3D、Tripo AI 云端生成；TripoSR、Hunyuan3D、ComfyUI 等本地部署模型（只要能写出 STL）；本机 Blender 通过 `blender_run` 执行 bpy 脚本生成 mesh。
- **复杂造型**：有机雕刻、角色和复杂曲面可走 Blender bpy（`blender_run`）或 mesh（`mesh_fit`）路径；这类工作流比参数化建模更复杂，效果取决于 Agent 和 Blender 脚本。
- **资产能力**：版本管理、四视图预览、交互式 HTML 查看器、SVG/DXF 工程图、STL/STEP/脚本导出。
- **证据与验证**：spec 命名尺寸/公差/来源、孔与壁厚特征，STL/STEP 实测报告；`model_validate` 逐项判定；`model_measure` 量孔/壁厚/平面间隙；`model_diff` 比版本；`model_likeness` 单视图 IoU、overlay 和姿态诊断（advisory）。二维 bbox 不代替孔位、壁厚和装配测量。
- **可打印性**：水密性与开放边检查、悬垂与支撑估计、薄壁检查、热床接触、摆放评分和 24 向排序。
- **切片与打印**：OrcaSlicer；Moonraker/Klipper（含 Snapmaker U1 实机验证）、OctoPrint、Bambu LAN、PrusaLink、通用 HTTP；多工具头/多材料槽。
- **平台与 Agent**：macOS、Linux、Windows 10/11 x64；Python 3.11+；MCP stdio 与 streamable HTTP；DSH、Claude Desktop、Claude Code、Codex、WorkBuddy、Trae 等 Agent。

## 尚未实现

- **自带大模型或聊天界面**：Print3D 是 MCP server，理解需求、写脚本、看图由 Agent 完成。
- **托管的云端建模平台**：它是单用户、自托管服务；HTTP 模式不应直接暴露到公网。

## ⚠️注意

- **不保证打印成功**：几何检查和可打印性评分是决策辅助，不是结构仿真或认证。
- **Windows 的隔离强度**：Windows 没有 POSIX `rlimit` 的等价物，生成代码只受墙钟超时和进程树终止约束；macOS / Linux 上还有 CPU 时间、文件大小和句柄数限额。`print3d capabilities` 的 `sandbox` 字段会如实报告这台机器能做什么。
- **Bambu LAN / PrusaLink 的真机验证**：适配器已有模拟测试，但尚未在对应硬件上完整验证；目前完成真机验证的硬件是 Snapmaker U1。
- **正式发行版**：项目仍是 Alpha；本版本的发行号为 `0.3.0`，已发布，可用上面的 `uvx` 固定版本安装。

## 致谢

0.2.0 的尺寸证据、轮廓比对和证据化验收设计参考了 [mfranzon/print3d](https://github.com/mfranzon/print3d)（MIT），参考版本为 [`3926182`](https://github.com/mfranzon/print3d/tree/392618250977311771607bb3dd854aa89cdae1bf)。感谢原作者开源这些机制；相关版权与完整许可文本见 [NOTICE](NOTICE)。

## License

MIT © 2026 ThinkArtWork。第三方参考与许可声明见 [NOTICE](NOTICE)。
