<div align="center">

# Print3D

<!-- mcp-name: io.github.ThinkArtWork/print3d -->

**自托管 3D 打印 MCP 服务 —— 从一句话到真正打印出来的零件。**

> 与同名项目 [mfranzon/print3d](https://github.com/mfranzon/print3d)（Hermes Agent 插件）不是同一个项目：本项目是独立 MCP 服务，覆盖参数化建模、切片与真机打印。

[![PyPI 版本](https://img.shields.io/pypi/v/Print3D?label=PyPI)](https://pypi.org/project/Print3D/)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](https://github.com/ThinkArtWork/Print3D/blob/main/LICENSE)
[![ThinkArtWork/Print3D MCP server](https://glama.ai/mcp/servers/ThinkArtWork/Print3D/badges/score.svg)](https://glama.ai/mcp/servers/ThinkArtWork/Print3D)

macOS / Linux / Windows · [使用手册](https://github.com/ThinkArtWork/Print3D/blob/main/docs/MANUAL.md) · [English](https://github.com/ThinkArtWork/Print3D/blob/main/README.en.md)

</div>

<table>
  <tr>
    <td width="50%" align="center">
      <img src="https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/parts-tray.png" alt="120 × 80 × 22 mm 三格收纳盘" width="440">
      <br><sub>120 × 80 × 22 mm 三格收纳盘 · build123d 脚本生成 · <code>model_preview</code> 渲染</sub>
    </td>
    <td width="50%" align="center">
      <img src="https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/temple.png" alt="三层中式楼阁" width="440">
      <br><sub>三层中式楼阁 · Blender 脚本 <a href="https://github.com/ThinkArtWork/Print3D/blob/main/docs/examples/build_temple.py"><code>build_temple.py</code></a> 生成 · Blender EEVEE 渲染</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <a href="https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/asset-hub.png">
        <img src="https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/asset-hub.png" alt="Asset Hub 资产看板：搜索、状态与标签筛选、模型预览与版本时间线" width="880">
      </a>
      <br><sub>资产平台 · <code>print3d asset serve</code> 本地 Web 看板（示例库）· 全文检索 / 状态与标签筛选 / 模型预览与版本时间线</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <a href="https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/tank-exploded.png">
        <img src="https://raw.githubusercontent.com/ThinkArtWork/Print3D/main/docs/images/tank-exploded.png" alt="主战坦克分件爆炸图：12 个部件沿装配方向展开，含炮塔、炮管、履带与轮组" width="520">
      </a>
      <br><sub>爆炸图 · 主战坦克分件（Blender 脚本分件与渲染）· 12 个部件、9 处楔形插口，可逐块切片打印</sub>
    </td>
  </tr>
</table>

## 功能

**把想法变成能打印的 3D 模型，并帮你检查、切片、送到打印机。** 不用先学建模，也不用记命令，把你的需求交给 Agent 就可以。

- **说需求，出模型**：用文字说明尺寸和用途，或给一张/几张参考图；Print3D 会选合适的方式生成 3D 模型，也能直接导入现有的 STL、STEP 等文件。
- **能改、能拆、能拼**：不满意就改脚本、生成新版本；大零件可以切成几块并加定位孔；多个零件可以检查是否装得上、会不会互相撞。
- **动手前先检查**：检查模型是否封闭、有没有太薄或悬空的地方，测量尺寸、孔和壁厚，并提示可打印性风险。
- **准备打印文件**：按打印机和材料选择切片配置，生成打印文件；支持常用切片软件和多种打印机，可预览、可复用已有结果。
- **管理打印机**：查看状态、上传文件、开始或取消打印，支持多喷头和多材料。
- **为 Agent 设计，也照顾安全**：可作为 MCP 服务接入 DSH、Claude、Codex 等 Agent；脚本经过检查，并在受限的子进程中运行；重要写操作和打印前有明确的确认步骤，密钥不会出现在对话里。
- **不只一种做法**：精确尺寸的零件用 build123d，复杂造型用 Blender，也可以使用云端/本地生成模型，或接入第三方建模引擎。

具体工具、参数和边界见下面的[支持什么](#支持什么)和[使用手册](docs/MANUAL.md)。

## 支持什么

- **输入**：一句话/尺寸约束、单张或多视图概念图（2–4 张）、参考图与手绘草图、现有 STL/GLB/OBJ、STEP 文件、Blender bpy 脚本。
- **建模路线与引擎**：先由只读 `route` 给出可走路线、推荐工具链和下一步。默认 build123d 参数化 CAD；内置 Sculta 与 FreeCAD 无头引擎适配（需本机安装对应 CLI/应用；FreeCAD 可处理 STEP 输入）；`cad.engines` 可按 `print3d-engine/1` 协议接入任意语言的第三方子进程引擎。`print3d engines` 查看状态并安装可自动安装的引擎（FreeCAD 仅提示下载地址）；`serve` 和 MCP 工具不会自动安装软件。
- **生成与复杂造型**：腾讯混元 3D、Tripo AI 云端生成（支持多视图）；TripoSR、Hunyuan3D、ComfyUI 等本地部署模型（只要能写出 STL）；本机 Blender 通过 `blender_scene` 执行 bpy 脚本或 op 生成 mesh，支持 Blender 4.2+、Cycles 四视图、可选的尺寸/可打印性证据、`scene.blend`、`facts.json`、带脚本 attach 快照与版本回退。有机雕刻、角色和复杂曲面可走 Blender 或 `mesh_fit`；效果取决于 Agent 与脚本。
- **切件与装配**：`model_split` 把 build123d 件按 1–3 个平面切成独立资产，支持切缝、dowel 销孔和装配接触图；`model_assembly` 对 2–6 个已建件做两两距离/干涉和声明接口判定；`model_fit` 量两 revision 的间隙、干涉和孔轴配合。切件位置、销径和公差由调用方决定，不做运动学或公差分析。
- **资产与验证**：版本管理、四视图预览、交互式 HTML 查看器、SVG/DXF 工程图、STL/STEP/脚本导出；带 spec 的构建写入验收检查点，spec 改动后自动失效。证据链涵盖 spec v2 命名尺寸、孔/壁厚特征、公差与来源，`model_validate` 逐项判定，`model_measure` / `model_diff` / `model_likeness`（advisory）与 `model_report`；三维实测优先，2D bbox 不替代孔、壁厚和装配判定。
- **资产平台**：以可重建的 SQLite 索引提供中英文全文检索（名称、标签、prompt）、状态与受控标签管理、出处时间线；模型之外，参考图、切片与打印记录也进入同一索引与看板，支持按类型/状态筛选、跨记录关联跳转与参考图原图查看。`print3d asset serve` 启动本地 Web 看板（仅绑定 `127.0.0.1`），模型抽屉可导出最新 STL 或发起切片。磁盘 manifest 仍是唯一真相，索引随时可重建。
- **可打印性与切片**：水密/开放边、悬垂与支撑估计、薄壁、热床接触、0–100 评分、24 向摆放排序、FDM/树脂设计下限；`printability_check` 的 `honest_limits` 说明启发式边界，评分不替代真实切片。切片适配 OrcaSlicer / PrusaSlicer / Bambu Studio，支持层高、填充、墙数、温度、流量、压力提前、线宽、风扇；可 dry-run，切片前复核 STL 哈希，支持检查点门槛与内容缓存。
- **打印**：Moonraker/Klipper（Snapmaker U1 实机打印验证）、OctoPrint、Bambu LAN、PrusaLink、通用 HTTP；多工具头和多材料槽；`send` 执行就绪白名单、型号匹配和源网格复检，`printer` 支持状态、槽位探测与取消。
- **平台与 Agent**：macOS、Linux、Windows 10/11 x64；Python 3.11+；MCP stdio 与 streamable HTTP；DSH、Claude Desktop、Claude Code、Codex、WorkBuddy、Trae 等 Agent；`print3d install-mcp` 写宿主配置，`print3d bundle` 生成 `.mcpb`。
- **安全边界**：工作区路径沙箱、脚本静态审查 + POSIX 子进程限额、精确确认串、凭据脱敏；打印机凭据只从环境变量或 `secrets.json` 读取，已有凭据的打印机不能经工具跨源改 `base_url`；概念图 URL 防 SSRF、Bambu 默认证书校验、`asset` 导出路径限于 `exports/`。Windows 无 rlimit 等价物，只有墙钟超时 + 进程树终止。

## 1.1.0 资产平台 P2：参考图、切片与打印记录（已发布）

- **参考图、切片与打印记录**：资产平台把工作区里的参考图（`references/`）、切片记录（`slices/`）和 `print.send` 打印记录（`jobs/`）纳入同一 SQLite 索引与本地看板；磁盘记录仍是唯一来源，坏记录跳过并计入 `skipped`，MCP 工具、参数与确认串不变（仍为 core 14 / standard 31 / all 41）。
- **检索、筛选与关联**：看板新增模型 / 参考图 / 切片 / 打印记录四类库，按类型与对应状态筛选（模型 active/archived/trashed，参考图 active，切片 succeeded/failed，打印记录 queued/running/succeeded/failed/cancelled），参考图卡片与抽屉显示原图，切片卡片与抽屉显示源模型的缓存缩略图（优先切片所用版本，无则取模型最新版本缩略图）；切片与打印记录展示元数据、失败原因与可点击的关联记录，模型详情可反查引用它的参考图、切片与打印记录。`/api/search`、`/api/facets` 支持 `type`，`/api/detail` 增加轻量 `related` 摘要。
- **看板中英文切换**：看板右上角提供「中文 / English」切换按钮，界面菜单、筛选、卡片状态、详情抽屉、导出菜单、切片参数弹窗与操作提示即时切换，无需刷新页面；首次打开按浏览器语言选择默认语言（中文浏览器为中文，其余为英文），选择保存在浏览器本地，多个看板标签页自动同步。左侧库菜单首项为「模型」（英文 `Models`）。资产名称、prompt、标签与后端错误详情保持原文。
- **看板多格式导出与自定义切片**：模型详情抽屉的「导出」弹出格式菜单，支持 STL、STEP（当前版本有 STEP 产物时可选，否则禁用提示）与 3MF（由最新可用版本 STL 现场封装为标准 3MF 并内嵌缓存缩略图，不额外依赖 lxml）；「切片」打开切片参数设置弹窗，可选择就绪切片目标并设置材料、层高、填充密度/图案、壁层数、顶层/底层数、喷嘴/热床温度、热床板类型（占位提示实时显示所选目标预设值，留空沿用预设；PrusaSlicer 目标提示覆盖限制）。切片完成后结果进入「切片」模块并自动打开新切片详情，失败时展示错误原因。看板写操作包括导出、切片、发送打印/重打与打印机管理，校验 `Host`、同源 `Origin` 与 `Content-Type`，不改模型状态、标签或名称。
- **看板打印机管理与发送/重打**：顶栏右侧新增「打印机」按钮，可管理 Bambu LAN、Klipper（Moonraker）、OctoPrint、PrusaLink 打印机；凭据只写 `secrets.json` 或读环境变量，永不回显页面。切片抽屉「打印」选择打印机并显示状态，已知离线提示先连接，未配置打印机时引导配置；打印记录抽屉「重新打印」复用同一 G-code（跳过幂等标记，保留锁、源模型校验与状态预检）。Bambu LAN 发送经 Bambu Connect 官方 URL scheme 移交完整切片工程结构的 `gcode.3mf`，移交成功的打印记录标注「已移交 Bambu Connect·待打印机执行」；未安装 Connect 时拒绝并给出安装指引。
- **床温与 Bambu Studio 切片修复**：未指定 `bed_temp` 与 `material` 时默认热床温度 65 °C（PLA/PLA+ 映射值同步为 65）；Bambu Studio 目标在无床温覆盖时始终补全 65 °C 显式覆盖，避免内置启动段回退 35 °C 导致脱板；解析并物化预设 `include` 模板，修复 A1 动态流量校准与热床调平不生效。看板 `/api/slice/options` 改为 stale-while-revalidate 并在启动时预热。
- **FreeCAD（macOS）签名保护**：FreeCAD worker 在导入标准库前设置 `sys.dont_write_bytecode = True`，阻止 FreeCAD 26.3.0 内嵌 Python 向签名 `.app` 包写入 `.pyc` 破坏代码签名。
- **迁移与性能**：索引 schema 升至 v3，首次启动自动迁移并重建；本机合成基准（714 条记录、8 个真实模型）全量重建约 79 ms，按类型检索中位 0.09–0.22 ms、facets 0.09 ms、详情 0.01 ms、模型关联查询 1.58 ms；单页 12 条搜索响应约 2.3 KB，详情响应按字段白名单裁剪。
- **文档与验证**：`docs/MANUAL.md` / `docs/MANUAL.en.md` 同步更新；macOS 全量 `PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q`：**1270 passed / 12 skipped / 0 failed**（238.97 s）；Windows x64 回归验收 **21 passed**（P2 15 项 + 打印机管理/发送/重打 6 项）、Bambu Connect 修复后 **32/32**，真实 Edge 浏览器与真实 Bambu Studio 切片覆盖；Bambu Lab A1 真机完成「切片 → `gcode.3mf` 移交 → Bambu Connect 导入 → 发送打印机 → 物理打印完成」全链，动态流量校准与热床调平生效；`ruff check src`、`print3d tools --check`（0 issues）通过；真实 Chromium 验证看板四类库、中英切换、关联跳转、多格式导出、自定义切片、打印机管理与发送/重打全流程。
- **版本与发布状态**：版本元数据同步为 1.1.0（Python 包、`server.json`、DSH bundle、npm 启动器）；`print3d-mcp@1.1.0` 固定 `print3d==1.1.0`。**1.1.0 已于 2027-01-03 发布到 GitHub Releases、PyPI 与 npm。** 详见 [1.1.0 发布说明](release-notes/RELEASE_NOTES_1.1.0.md)。

<details>
<summary>历史版本（0.4.2 – 1.0.1）</summary>

## 1.0.1 看板缩略图修复（已发布）

- **资产看板缩略图**：修复真实预览图因 `hidden` 与 `loading="lazy"` 冲突而永不加载的问题。有预览的资产现在直接显示缩略图，加载完成后淡入；加载失败或无预览时仍回退到占位图形。详情抽屉、搜索、状态与标签筛选行为不变。
- **文档与样例**：README 顶部新增资产平台只读看板截图与主战坦克分件爆炸图（12 个部件、9 处楔形插口），中英文同步。
- **版本与兼容性**：Python 包、`server.json`、DSH bundle 与 npm 启动器同步为 1.0.1；`print3d-mcp@1.0.1` 固定 `print3d==1.0.1`。无新增工具、无 schema 或数据格式变更；工具面仍为 core 14 / standard 31 / all 41。
- **验证**：macOS 全量 `PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q`：**1261 passed / 12 skipped / 0 failed**（238.43 s）；`ruff check src`、`print3d tools --check`（core 14 / standard 31 / all 41，0 issues）、版本一致性（2 项）与资产平台定向测试（20 项）通过；真实 Chromium 实测看板 7 张预览图加载完成并淡入，搜索、标签筛选与详情抽屉预览正常。
- **说明**：本版不含 Bambu Connect 交接；Bambu LAN 的已知问题与 1.0.0 相同，详见 [1.0.0 说明](release-notes/RELEASE_NOTES_1.0.0.md) 与本版发布说明。

## 1.0.0 资产平台与稳定性强化（已发布）

- **资产平台**：新增 7 个资产工具（`asset_detail`、`asset_list`、`asset_reindex`、`asset_rename`、`asset_search`、`asset_status`、`asset_tag`）；tier 分布 **14 / 31 / 41**，已有工具名、schema 与确认串不变。以磁盘 manifest 为唯一真相，提供可重建 SQLite 索引与 FTS5 中英文全文检索（名称、标签、prompt）、状态（active/archived/trashed）与受控标签管理、出处时间线；`print3d asset serve` 只读 Web 看板仅绑定 `127.0.0.1`、校验 `Host`，详情只返回展示字段。
- **稳定与安全**：补齐 SQLite 迁移并发锁与原子建表、`LIKE` 通配符转义、索引重建串行化、浏览游标上限与校验；Web 详情接口只返回展示字段，初始状态 JSON 防止脚本闭合注入，并恢复工具读取注解。
- **更快、更省 token**：资产平台高频检索基准 123–142×（默认检索 15.22 → 0.11 ms，短词 15.86 → 0.12 ms），宽泛 FTS 10.06×；facets 12.19 → 13.26 ms 略有回退。5 个资产相关核心文件 1831 → 1511 行（−17.48%）；资产工具组协议载荷 3330 → 2571 字符、793 → 641 token（−19.17%），全部 41 个工具协议载荷 21,592 → 20,833 字符、5,329 → 5,177 token。
- **文档与验证**：修正 `Cache-Control`、`Host` 校验、`standard/all` 工具数与写入说明。macOS 全量 `1259 passed / 12 skipped`；Windows 11 x64 回归无 Blender gate `1200 passed / 71 skipped`，Blender 5.3.0 gate `1218 passed / 53 skipped / 0 failed`；`ruff check src`、`tools --check` 通过。Windows 首轮 8 个失败均为测试夹具环境问题（cp936 写入无编码 shebang、Blender 不在搜索路径），r2 修复测试后全绿。Windows 回归期间定位的 `probe_slots` 修复已合入 1.0.0：Bambu 适配器补齐 `filament_slots()`，返回结构化不可用提示，不再崩溃或清空手工配置的槽位表；合入后 macOS 全量复跑 `1260 passed / 12 skipped`。
- **兼容性**：新增 7 个 `asset_*` 工具；`standard` 31、`all` 41（0.9.1 为 14 / 28 / 34）；既有工具名、schema 与确认串不变。npm 启动器 `print3d-mcp@1.0.0` 固定 `print3d==1.0.0`。


## 0.9.1 引擎闭环、按需上下文与 3MF 网格编辑（已发布）

- **引擎闭环**：`route` 的 `next.arguments` 现在直接带上推荐引擎，返回值新增 `recommended_engine`；`model_write` 新建资产不传 `engine` 时，会自动使用 route 推荐且已安装的引擎；没有可用引擎时返回带 `print3d engines install ...` 的明确错误。`route_check` 会提示引擎与参数路线不一致。
- **就绪探测共享**：`route`、`capabilities`、`model_write` 共用一份按配置指纹缓存的 readiness 快照（CAD / Blender 各只探测一次）；`route(refresh=True)` 可强制刷新，云端 provider 仍每次实时判断。
- **tier 与提示**：`core` 增至 14 个工具（加入 `route` 与 `job_status`），`standard` 28，`all` 34；server 的 instructions 按 tier 生成，轮询统一提示 `job_status(job_id, view="summary")`，终态后再取完整结果。只读 `mesh_compare`/`mesh_inspect` 和写入 `mesh_hole_resize`/`mesh_repair` 仅在 `all`。
- **3MF 网格编辑**：新增 4 个工具直接读写 workspace 内的 `.3mf`：`mesh_inspect` 检查对象与孔洞候选，`mesh_compare` 对比两份文件，`mesh_hole_resize` 按 `hole_id` 调整孔径，`mesh_repair` 修复几何与法线；写入工具需要确认串、写到新 `out_path` 并自动重新解析验证。保留 3MF 元数据、切片器配置、缩略图与 triangle 属性；组件实例变换只保留、不解释。新增 `networkx` 依赖。
- **上下文更省**：MCP instructions 分三档生成并精简；工具描述去重，`list_tools` 去掉 schema 里 pydantic 的默认值。全量静态上下文 22,811 → 19,598 字符（含 4 个新工具），DeepSeek-V3 token 5,955 → 5,247；不计新工具为 17,275 字符 / 5,024 token（−24.3% 字符）。
- **安装与诊断**：缺 build123d 时 `print3d doctor` 的 `cad` 检查从 fail 改为 warn；`print3d init` 的 next 提示改为 capabilities/engines 与按需 API key；README/MANUAL 纠正 uvx 临时环境不保留建模引擎、`cad` 检查范围等表述。
- **兼容性**：tier 分布 **14 / 28 / 34**；`route` 响应新增 `recommended_engine`、`availability.parametric`；`model_write` 新建资产不传 `engine` 时会自动选择推荐引擎（默认引擎可用时行为不变）。既有工具名与 `confirm` 串不变。
- **验证**：macOS 全量 `1240 passed / 12 skipped`；`ruff check src`、`print3d tools --check` 通过。

## 0.9.0 安全、引擎与完整性审查修订（已发布）

- **安全**：打印机凭据只从 `PRINT3D_PRINTER_<ID>_<ROLE>` 或 `secrets.json` 的 `printers.<id>.<role>` 读取，工具不能再指定任意环境变量名或借用云 provider 的密钥；已有凭据的打印机不能经工具跨源修改 `base_url`。流量校准 G-code 和 Bambu TLS 设置只能由操作员写 `config.json`；Bambu LAN 默认校验证书；概念图 URL 下载补上防 SSRF 并在每次重定向复核；`asset(action="export")` 的 `out_path` 只能在 `exports/` 内。
- **引擎**：不写 `engine=` 的 `model_write(asset_id=...)` 现在会沿用资产已有引擎；`print3d engines install build123d` 安装到实际探测的 `cad.python` 解释器；非零退出码一律算失败；建模引擎子进程在 POSIX 上都有 CPU/文件/句柄限额；FreeCAD 可单独提供 STEP 路线。
- **完整性**：已有成功版本的 `model_build` 失败不再擦掉上一份成功状态/产物；`input=` 成功后才替换；旧 STEP 产物不会残留；损坏的 `job.json` 会被跳过；成功后的终态写盘失败也会记为失败任务。
- **更快、更省上下文**：默认 `server.payload_mode="compact"`，且工具结果不再携带重复的 `structuredContent`；`model_measure` 只算一次壁厚，特征测量复用暖进程，可打印性检查与查看器复用已有结果。
- **兼容性**：工具数与确认串不变。`structuredContent` 不再返回（依赖它的宿主改读文本块的 JSON）；旧打印机的 `api_key_env` / `access_code_env` / `password_env` 字段已忽略（迁移见手册 §10.1）；新 `model_write` 的 `engine` 参数默认值为 `""`（新资产仍用 build123d，已有资产沿用原引擎）；Bambu 自签名证书请按手册设置 `tls_ca_file` 或显式 `tls_insecure`。
- **验证**：macOS 全量 1102 passed / 12 skipped / 0 failed；Windows 全量 1061 passed / 53 skipped / 0 failed，并发作业用例重复 20 次 20/20。
- 详细行为见手册 §5.7–5.9、§9、§10、§11。

## 0.8.0 建模引擎扩展（已发布）

- **可插拔建模引擎**：`model_write(..., engine="build123d")` 默认仍是 build123d，老脚本无需修改；新增内置引擎 `sculta`、`freecad`，并支持在 `cad.engines` 中声明第三方子进程引擎。一个资产只属于一个引擎。
- **Sculta（原 Forma）**：外部无头多面体引擎（`npm install -g sculta-3d`），`.sculta` 脚本输出 STL + STEP，不能导入 STEP；`cad.sculta_path` 可指定可执行文件。
- **FreeCAD 无头引擎**：`freecadcmd` 执行 `build_part()`（使用 `Part` 等 FreeCAD 模块），输出 STL + STEP，支持 STEP 输入；`cad.freecad_path` 可指定 `freecadcmd`（macOS 自动查找 `/Applications/FreeCAD.app`）。
- **第三方引擎**：在 `cad.engines` 中声明 `command`，用任意语言实现 `print3d-engine/1` 协议（`probe` / `check` / `build`，子进程 + JSON）。
- **发现、安装与自检**：新增 `print3d engines` 与 `print3d engines install build123d|sculta`（`freecad` 只给出下载地址）；`capabilities.engines` 增加 `version`，`route.availability` 增加 `engines`；`print3d doctor` 增加 `engine:<name>` 检查。**`serve` 与 MCP 工具不会自动安装软件。**
- **兼容性**：`build123d` 依赖上限收窄为 `<0.15`（0.15.0 改用 nanocct、不再提供 OCP）；修复 Windows 作业文件锁与 `job.json` 读取竞态。MCP 工具数与 tier 分布不变。
- 详见中英手册 5.7–5.9。

## 0.7.3 优化与修复（已发布）

- **DSH 插件兼容**：`print3d-mcp` 的 `engines.dsh` 改为只设下限 `>=0.3.0-rc.3`，不再把 DSH 0.3.x 判为不兼容；修正 DSH bundle 中遗留的 `print3d==0.6.1` 锁定（改为 `print3d==0.7.2`，其 Python 代码与 0.7.3 相同）。
- **无 API 变化**：Python 服务代码与 0.7.2 相同；工具、参数与 `confirm` 字符串不变。

## 0.7.2 优化与修复（已发布）

- **审查修复**：打印闸门缓存键纳入 gate 自身源码；查看器按面数预算保留最新/选中版本，不再因历史累积超限而整体不可用；`model_show` 默认不返回完整脚本（需要脚本时传 `include_script=True`），并支持 `history_limit` 与 `include_params=False`；`job_status` 支持 `view="summary"`。
- **更快**：`route` 的就绪探测改为进程内缓存（热调用约 0.035 ms，独立 `cad.python` 探针只跑一次）；`orientation_plan` 的 24 向结果按内容缓存（重复调用约 5.6×）；同一次切片链路只计算一次 STL 摘要；`system_status` 的任务计数只读记录头。
- **更省上下文**：新增 `server.payload_mode: "compact"`（同一份 JSON 去缩进，`structuredContent` 与字段不变）；`model_show` 分页/省略参数、`job_status` 摘要可把 2.3 万–6.5 万字符的响应压到 0.6k–2.3k。
- **兼容性**：默认仍是完整 payload 与全量历史；`model_show` 默认省略脚本属于默认响应变小、字段仍在的变化，需要脚本时显式传参。

## 0.7.1 优化与修复（已发布）

- **更快**：建模/测量/切片新增按内容寻址的缓存，POSIX 上的子进程改用常驻解释器池；本机基准 `model_build` 预热后约 0.08 s（此前约 2.1 s），重复 `model_measure` 约 0.002 s，相同切片请求命中缓存约 0.05 s。
- **更省上下文**：工具 JSON Schema、MCP instructions 与技能文档全面精简，静态上下文从 52,299 降到 36,151 字符（−30.9%），单次会话采样 73,630 → 56,079（−23.8%）；工具名、参数与 `confirm` 字符串不变。
- **审计修复**：缓存键纳入 STL/STEP 指纹与代码版本；降级特征不缓存；`download_model` 拒绝解析到私网/回环的地址；超时/取消退出码统一为 `None`；`model_drawing`/`model_view` 默认取已构建 revision；切片前复核 STL 哈希；热池故障自动回退冷路径。
- **兼容性**：首次调用因缓存为空会冷启动；本地 provider 下载需显式 `providers.cloud.<id>.allow_private=true`；切片命中缓存时结果 metadata 增加 `reused` / `cache` 字段。

## 0.7.0 新增（已发布）

- **装配接口判定**：`model_assembly` 新增 `pairs=[{id, a, b, min_gap_mm, allow_overlap, required}]`，对声明的接口逐对判定间隙与互穿；`a`/`b` 支持 `asset_id@revision` 与一对多组合（间隙取最小、干涉求和），`required=false` 只记 warning；未列出的关系只测量、不判定。
- **验收检查点**：带 spec 的 `model_build` 成功后把验收结果写入 revision（记录 spec 哈希、状态与逐项结果），spec 改动后检查点自动失效；`blender_scene(action="inspect")` 回显 `validation` / `validation_stale`；`slice(require_checkpoint=True)` 拒绝没有新鲜检查点的 revision。
- **上下文瘦身**：`model_preview` 默认 `attach="iso"` 只内联一张图（`all` 全部、`none` 只给路径），`model_likeness` 同样支持；`blender_scene(action="ops", op="bevel")` 可按单个动词查询；工具 JSON Schema 去掉 pydantic 生成的 `title`；`print3d://assets` 资源从 100 条降到 20 条；MCP instructions 精简为更短的工作流。
- **可打印性证据**：壁厚估计新增 `p50_mm` / `max_mm` 分位数，`printability_check` 增加 `honest_limits`，说明射线采样与 45° 悬垂估计的边界。
- **Blender attach 快照**：带脚本 attach 前先保存当前场景 `.blend` 快照并在结果中返回路径，方便回退与复现。

## 0.6.2 修复（已发布）

- **Bambu LAN 状态**：A1 在订阅后主动推送的 `msg:1` 增量快照（常只含 `wifi_signal`/`bed_temper`）不再被当成请求回复；`printer(action="status")` 不再恒为 `unknown`/`ready=false`，而是请求完整报表后返回真实状态。
- **Bambu LAN 上传**：Bambu 的 FTPS 不回应数据连接上的 TLS `close_notify`，上传不再在数据已送达后报超时；`send` 能把 3mf 正常传到打印机的 `/cache`。
- **Bambu 虚拟挤出头**：起始 G-code 里的 `T255`（退料回 AMS）与 `T1000`（挤出校准）不再被当成真实工具头，单喷嘴 A1 的切片不会再被 `send` 以“用不到的工具头”拒发。
- 首次在真实 Bambu Lab A1（LAN 模式）上验证连接、状态读取、切片与上传；启动打印尚未实机验证。

## 0.6.1 修复（已发布）

- 修复 `route` 在 `decomposable=False` 时先命中 organic 分支、导致 `dimensions` / `both` 不可达的问题；尺寸验收现在优先推荐参数化路线。
- 通用 HTTP 打印机真正支持 `auth.type=header`，并统一 status/start/cancel/upload 的 header 模板与校验。
- `send` 使用切片记录中的源 STL SHA-256 与 `allow_open` 证据重新校验；旧记录缺少证据时 fail closed，不再静默跳过打印性复检。
- `job.json` 的 transition / set_progress / add_artifact 改为锁内读—改—写，避免并发丢更新。
- G-code 工具宏裁剪改为同目录临时文件 + 原子替换，保留原权限；资产 manifest 锁恢复为 `manifest.json.lock`。
- 图片输入统一大小、格式、像素与可解码校验；补齐类型注解并完成 `ruff format`。

## 0.6.0 新增（已发布）

- **建模路线判断**：新增只读工具 `route`，按需求、图片、STEP/mesh、Blender 和本机 provider 状态返回可用路线、推荐工具链、不可用原因和下一步。
- **平面切件与装配**：新增 `model_split`，支持 1–3 个平面切件、切缝、dowel 销孔和 assembly 接触图；当前只支持 build123d 资产，写入新资产且必须显式确认。
- **多视图生成**：`generate(images=[...])` 接受 2–4 张概念图（front 必填，重复视角拒绝），Tripo 与混元均支持；提交前做尺寸/哈希/重复图预检。
- **多参考图追溯**：`model_write` 与 `blender_scene` 可记录多张 reference；`model_likeness` 可从 `references.json` 自动取 mask。
- **生成资产恢复**：cloud/local 生成成功写入 `built`；启动时恢复旧 `pending` 记录，坏 `model.stl` 不再被误标为 built；`asset_list` 的 `built` 只统计 `built`，并新增 `orphaned_revisions`。
- **工具面**：`core` 12 / `standard` 28 / `all` 30；旧工具名和 schema 不变，唯一语义变化是 `asset_list.built` 不再计入 pending。
- **验证**：macOS 777 passed / 12 skipped；Windows 775 passed / 14 skipped / 0 failed（普通与 Blender 闸门）；`routing+split` 37、`cloud_multiview` 17、`assets` 25 重点用例通过。

## 0.5.3 修复（已发布）

- Blender STL 导入统一为 **1 Blender unit = 1 mm**，20 mm 立方体不再变成 0.02 mm；新增真实 Blender 导入→导出往返测试。
- Blender repair 提前到 bounds/facts/材质之前，facts 记录 `repaired` / `repair_failed` / `imported` / `original`；`bmesh` 用 `try/finally` 释放。
- `model_fit` / assembly 在距离或干涉测量失败时返回 `None` 与 `needs_evidence` / `unknown`，不再把失败写成 `0.0`；合法的双 `0.0` 仍表示 contact。
- `size_mm`、`max_dimension_mm`、`progress`、云/本地缩放、`timeout` 和 drawing 等入口拒绝 NaN/Inf。
- Bambu MQTT 使用实际生效的超时，检查 publish 返回码，错误文案不再声称等待了并未等待的时间。
- `blender_scene` 的带脚本 `attach` 需要 `confirm="ATTACH <port>"`，`rollback` 需要 `confirm="ROLLBACK <asset_id>"`；无脚本 attach 仍是只读探针。
- 删除 `scene_dispatch` 不可达的重复后台构建分支；tier 过滤退出时恢复 `server.tool`，避免重复包装。
- `feature_report` 空列表返回 `not_applicable`；进程超时/取消收尾共用一套逻辑；mesh 统计复用 unique，wall 分位数一次计算。

## 0.5.2 修复（已发布）

- `config.json` 的打印机合并改为**在锁内合并字段**：并发更新同一台打印机时，后写入者不会再回滚别人刚改的字段。
- Windows 上 `msvcrt` 的锁冲突错误（`ERROR_LOCK_VIOLATION`）按“已被占用”处理，不再让 CLI/服务器启动直接报错。
- 失败重建会清空该 revision 的产物映射（文件留作诊断），`asset_export` 不再导出上一版残留的 STL。
- 新建任务先取得执行租约、再写 `job.json`，避免启动恢复把刚提交的任务误判为遗留任务。
- 启动恢复只在服务器启动时执行；只读 CLI 命令不再改写遗留任务状态。
- 切片记录区分**原始请求** `options` 与**规范化后的** `effective_options`；`effective` 块记录可证明的 profiles、统计和 warnings（`complete=false` 声明证据边界）。
- `slice` 的控制参数改为严格解析：`allow_open` 只接受 JSON 布尔，`slot` 只接受整数或整数字符串，`timeout_s` 只接受非负有限数值；非法值在加载模型前返回 `invalid_argument`。
- 失败 revision 对 `printability_check`、`orientation_plan`、`model_measure`、`model_fit` 也不再可读，与预览/校验/切片一致。

## 0.5.0 变更（已发布）

- `config.json` 写入增加跨进程锁（POSIX `flock` / Windows `msvcrt.locking`），两个进程同时保存打印机不再互相覆盖。
- `send` 对切片时 `allow_open=True` 的结果再做一次源网格检查：开放/空网格不允许上传。
- 本机 bridge token 目录在 POSIX 上创建为 `0700`，token 文件保持 `0600`。
- 旧工具名（0.4.0 之前的 19 个）在 0.5.0 已从 MCP 面移除：不再注册、不可调用；迁移请用分组工具（`printer`/`slice`/`asset`/`recipe`/`image`/`generate`/`blender_scene`）；**没有兼容开关**。
- G-code 解析拆到 `print3d/gcode.py`；新增核心旅程、配置并发写、默认工具面测试。

## 0.4.3 修复（已通过 Windows 回归）

- 失败构建现在标记为 `failed`，不再遮蔽上一版：`model_build` 失败不复制产物，`model_preview`/`model_measure`/切片默认跳到最近一个可用 revision，显式指定失败 revision 会报错。
- `send` 改为显式就绪白名单：只有在线且 `idle/ready/standby/operational/finished` 的打印机接收新任务；`unknown/offline/error/preparing` 拒绝。
- 打印机 HTTP 客户端不再跟随重定向：3xx 直接报错，避免 API Key/自定义头被转发到其它源。
- 切片参数负数改为报错（0 仍表示未设置），不再静默忽略。
- `printer_save` 默认合并：更新一个字段不会清空已配置的槽位、密钥环境变量或 `http` 配置；需要全量覆盖时传 `mode="replace"`。
- OCC 实体有效性（`is_valid=false`）进入证据判决：网格闭合但实体无效时给 `warn`，不再显示 pass。

## 0.4.2 更新与 Agent 集成

2026-12-07 发布。重点是把工具面做成可分层的 Agent 集成面。

- **工具分层**：`core`（12）/ `standard`（28）/ `all`（30，默认）；`printer`、`slice`、`asset`、`recipe`、`image`、`generate`、`blender_scene` 按 `action=` 分组，旧名仍可调用但不列出。
- **Agent 集成**：`print3d://printers|assets|jobs|capabilities` 只读资源，加 `design_part`、`review_print`、`repair_print`、`choose_recipe` 四个提示词；`print3d install-mcp` 一键写 Claude Desktop/Cursor/Gemini CLI/Windsurf/Claude Code/Codex（默认 dry-run）；`print3d bundle` 生成 `.mcpb`，附 Dockerfile。
- **配方与技能**：内置配方覆盖 build123d 与 Blender 两条路径，统一返回 spec v2；`print3d-design`、`print3d-blender` skill 可安装。
- **切片器**：新增 PrusaSlicer / Bambu Studio 适配；Bambu JSON 预设继承合并、Prusa 读 `.ini` 的 `bed_shape`，A1/MK4 床尺寸已回归。
- **新工具**：`design_rules`（带出处规则）、`model_assembly`（STEP 装配接触图）、`model_report` 批注/before-after；`blender_scene` 支持渲染、`.blend`、facts、回退和可选 GUI attach。
- **验证与边界**：全量测试与 ruff 通过；PrusaSlicer 2.9.7、Bambu Studio 02.09.02.62 真实二进制跑通切片；Windows x64 回归 488 passed / 0 failed（含 GUI attach）。Prusa/Bambu 尚未实机打印，详见 [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.4.2)。

</details>

## 安装

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)；支持 macOS、Linux、Windows 10/11 x64。推荐从 [PyPI](https://pypi.org/project/Print3D/) 安装，不需要 clone 仓库。

### 交给 Agent 安装（推荐新手）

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

### 推荐：uvx

```bash
uvx --python 3.11 --from "print3d==1.1.0" print3d init
uvx --python 3.11 --from "print3d==1.1.0" print3d capabilities
uvx --python 3.11 --from "print3d==1.1.0" print3d doctor
```

核心包不再强制安装 CAD 依赖：首次只下载 Python 3.11（本机没有时）和核心依赖，切片、打印、Blender、云端/本地网格生成、STL 导入与预览都能直接用。参数化建模和 STEP 特征测量需要建模引擎，到用的时候再装默认引擎 build123d：

```bash
uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d
```

这条命令会把 build123d/OCP（约 250 MB）装进上面同一个 uvx 环境；`print3d engines` 可以查看全部引擎状态。也可以改用 FreeCAD（自行安装，`print3d engines install freecad` 只给下载地址）、Sculta（`print3d engines install sculta`）或 `cad.engines` 声明的第三方引擎。想一步装好 CAD，把命令里的 `print3d==1.1.0` 换成 `print3d[cad]==1.1.0` 即可。

`uvx` 在隔离环境运行，不会全局安装；该环境的缓存被清理或规格变化后，装进去的建模引擎不会保留。首次启动要下载 Python 与核心依赖，耗时取决于网络与包镜像，可能超过客户端的默认超时；需要长期使用时建议改用持久安装：先 `uv tool install "print3d==1.1.0"`，再把 `command` 改成 `print3d`，建模引擎也用同一个 `print3d` 命令安装。还没装 build123d 时，`print3d doctor` 的 `cad` 项是 `warn`（不影响 `ok`）并给出安装命令，装好 build123d 后变为 `pass`（0.9.0 中该项仍是 `fail`，下一补丁版起改为 `warn`）；这一项只检查 build123d，安装 FreeCAD 不会让它变成 `pass`，全部引擎的状态看 `print3d engines`。

### 备选：npx

已安装 Node 18+ 时可用 npm 启动器（内部回退到同一个 `print3d==1.1.0`）：

```bash
npx -y print3d-mcp init
npx -y print3d-mcp doctor
```

MCP 客户端把 `command` 设为 `npx`、`args` 设为 `["-y", "print3d-mcp", "serve", "--stdio"]`。npm 包同样默认不带 CAD 依赖；需要建模时运行 `npx -y print3d-mcp engines install build123d`，或设 `PRINT3D_SPEC="print3d[cad]==1.1.0"` 一步装好。

从 0.3.0 起，PyPI 包拆成核心与 CAD 扩展：`print3d` 只装 MCP 服务、切片和打印控制，`print3d[cad]` 额外装 build123d/OCP（约 250 MB）。从 0.8.0 起建模引擎可插拔，核心包不再强制依赖 build123d：`print3d engines` 查看引擎，`print3d engines install build123d|sculta` 按需安装，FreeCAD 需自行安装。源码开发用 `uv sync --extra dev --extra cad`；只做切片/打印可省略 `--extra cad`，之后用 `uv run print3d engines install build123d` 装引擎。安装后先跑 `print3d doctor` 自检。

把 Print3D 加到 Agent（DSH、Claude Desktop、Codex、WorkBuddy、Trae 等）：

```json
{
  "mcpServers": {
    "print3d": {
      "command": "uvx",
      "args": ["--python", "3.11", "--from", "print3d==1.1.0", "print3d", "serve", "--stdio"]
    }
  }
}
```

`command` 必须能被 Agent 找到：放在 PATH 上，或写绝对路径（Windows 用 `uvx.exe`）。从 GUI 启动的 Agent 可能没有 `~/.local/bin`，这时用 `command -v uvx` 的结果。若改用 `uv tool install`，把 `command` 换成 `print3d`，`args` 换成 `["serve", "--stdio"]`。需要参数化建模时，用同一个 `--from` 规格运行 `uvx --python 3.11 --from "print3d==1.1.0" print3d engines install build123d`，引擎会装进 Agent 实际使用的那个环境；也可以直接把配置里的规格换成 `print3d[cad]==1.1.0`。注意临时 `uvx` 环境的缓存被清理后引擎需要重装；长期使用请改用 `uv tool install`。

本地建模、预览和导出不需要任何 API key；只有使用概念图、云端生成等功能时需要你预先开通相应的付费账号：

```bash
export TRIPO_API_KEY=...          # Tripo AI
export HUNYUAN3D_API_KEY=...      # 腾讯混元 3D
export OPENAI_API_KEY=...         # 概念图 / images provider
```

本地部署模型不需要云端 key，在 `providers.local` 里配置命令即可。Agent 接入、HTTP 模式、密钥管理和排错见[使用手册](https://github.com/ThinkArtWork/Print3D/blob/main/docs/MANUAL.md)。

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

## 尚未实现

- **自带大模型或聊天界面**：Print3D 是 MCP server，理解需求、写脚本、看图由 Agent 完成。
- **托管的云端建模平台**：它是单用户、自托管服务；HTTP 模式不应直接暴露到公网。

## ⚠️注意

- **不保证打印成功**：几何检查和可打印性评分是决策辅助，不是结构仿真或认证。
- **Windows 的隔离强度**：Windows 没有 POSIX `rlimit` 的等价物，生成代码只受墙钟超时和进程树终止约束；macOS / Linux 上还有 CPU 时间、文件大小和句柄数限额。`print3d capabilities` 的 `sandbox` 字段会如实报告这台机器能做什么。
- **Bambu LAN / PrusaLink 的真机验证**：Bambu LAN 已在 Bambu Lab A1 上完成「切片 → `gcode.3mf` 移交 → Bambu Connect 导入 → 发送打印机 → 物理打印」全链真机验证，动态流量校准与热床调平生效；A1 固件仍拒绝未经 Bambu Connect 的 LAN 直连启动（`0500-4003`），官方通道是 Bambu Connect 深链移交。`printer(action="probe_slots")` 对 Bambu 返回结构化不可用提示（不会崩溃，也不会清空手工配置的槽位表），`cancel` / `flow_calibrate` 未做真机验证；X1 / P1 未验证。PrusaLink 仍只有模拟测试。完成完整真机打印验证的硬件为 Snapmaker U1 与 Bambu Lab A1（经 Bambu Connect）。
- **正式发行版**：`1.1.0` 已于 2027-01-03 发布到 GitHub Releases、PyPI 与 npm；上一版本为 `1.0.1`（2026-12-30）。1.0 起遵循语义化版本，破坏性变更只会在主版本发生，升级前请看 Release notes。

## 历史版本

已发布版本使用独立 tag 与 GitHub Release，不覆盖、不移动；固定版本时用精确版本号安装。各版本发布说明归档在 [release-notes/](release-notes/README.md)。

| 版本 | 发布 | 安装 | 说明 |
| --- | --- | --- | --- |
| 1.1.0 | 2027-01-03 | `print3d[cad]==1.1.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v1.1.0) |
| 1.0.1 | 2026-12-30 | `print3d[cad]==1.0.1` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v1.0.1) |
| 1.0.0 | 2026-12-30 | `print3d[cad]==1.0.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v1.0.0) |
| 0.9.1 | 2026-12-22 | `print3d[cad]==0.9.1` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.9.1) |
| 0.9.0 | 2026-12-22 | `print3d[cad]==0.9.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.9.0) |
| 0.8.0 | 2026-12-21 | `print3d[cad]==0.8.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.8.0) |
| 0.7.3 | 2026-12-17 | `print3d[cad]==0.7.3` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.7.3) |
| 0.7.2 | 2026-12-13 | `print3d[cad]==0.7.2` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.7.2) |
| 0.7.1 | 2026-12-12 | `print3d[cad]==0.7.1` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.7.1) |
| 0.7.0 | 2026-12-11 | `print3d[cad]==0.7.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.7.0) |
| 0.6.2 | 2026-12-10 | `print3d[cad]==0.6.2` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.6.2) |
| 0.6.1 | 2026-12-10 | `print3d[cad]==0.6.1` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.6.1) |
| 0.6.0 | 2026-12-10 | `print3d[cad]==0.6.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.6.0) |
| 0.5.3 | 2026-12-09 | `print3d[cad]==0.5.3` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.5.3) |
| 0.5.2 | 2026-12-08 | `print3d[cad]==0.5.2` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.5.2) |
| 0.5.1 | 2026-12-06 | `npx print3d-mcp@0.5.1` | 仅 npm · [npm](https://www.npmjs.com/package/print3d-mcp/v/0.5.1) |
| 0.5.0 | 2026-12-06 | `print3d[cad]==0.5.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.5.0) |
| 0.4.2 | 2026-12-06 | `print3d[cad]==0.4.2` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.4.2) |
| 0.3.0 | 2026-12-06 | `print3d[cad]==0.3.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.3.0) |
| 0.2.0 | 2026-12-01 | `print3d[cad]==0.2.0` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.2.0) |
| 0.1.1 | 2026-11-25 | `print3d[cad]==0.1.1` | [Release](https://github.com/ThinkArtWork/Print3D/releases/tag/v0.1.1) |
| 0.1.0 | 2026-11-24 | `print3d==0.1.0` | [PyPI](https://pypi.org/project/print3d/0.1.0/) · [npm](https://www.npmjs.com/package/print3d-mcp/v/0.1.0) |

0.9.1 已同时发布到 GitHub Release、PyPI 与 npm：引擎闭环、按需上下文与 3MF 网格编辑，详见 [发布说明](release-notes/RELEASE_NOTES_0.9.1.md)；npm 的 `print3d-mcp@0.9.1` 固定 `print3d==0.9.1`。0.9.0 已同时发布到 GitHub Release、PyPI 与 npm：安全、引擎与完整性审查修订，详见 [发布说明](release-notes/RELEASE_NOTES_0.9.0.md)；npm 的 `print3d-mcp@0.9.0` 固定 `print3d==0.9.0`。0.8.0 已同时发布到 GitHub Release、PyPI 与 npm；0.7.3 已同时发布到 GitHub Release、PyPI 与 npm（npm 启动器默认运行 `print3d==0.7.2`；两者 Python 代码相同）；0.7.2 已同时发布到 GitHub Release、PyPI 与 npm；0.7.1 已同时发布到 GitHub Release、PyPI 与 npm；0.7.0 同样三处发布；0.6.2 同样三处发布；0.6.1 同样三处发布；0.6.0 同样三处发布。0.5.3 已同时发布到 GitHub Release 与 PyPI。0.4.0、0.4.1、0.4.3 是发布前的构建/回归版本，已被 0.4.2、0.5.0 取代，没有 PyPI/GitHub 发布；0.5.1 只发布到 npm（`npx print3d-mcp@0.5.1`），PyPI 与 GitHub 未发布。0.7.3 是 DSH 插件兼容性修复版：DSH 版本要求只设下限 `>=0.3.0-rc.3`，并修正 DSH 行遗留的 `print3d==0.6.1` 锁定；npm 的 `print3d-mcp@0.7.3` 仍固定 `print3d==0.7.2`（Python 代码与 0.7.3 相同）。0.8.0 是建模引擎扩展版：新增 Sculta、FreeCAD 无头引擎与 `cad.engines` 第三方引擎协议；npm 的 `print3d-mcp@0.8.0` 固定 `print3d==0.8.0`。

## 致谢

0.2.0 的尺寸证据、轮廓比对和证据化验收设计参考了 [mfranzon/print3d](https://github.com/mfranzon/print3d)（MIT），参考版本为 [`3926182`](https://github.com/mfranzon/print3d/tree/392618250977311771607bb3dd854aa89cdae1bf)。感谢原作者开源这些机制；相关版权与完整许可文本见 [NOTICE](NOTICE)。

0.9.1 的 3MF 网格解析、编辑和 3MF MCP 工具移植自 [HKUDS/CLI-Anything](https://github.com/HKUDS/CLI-Anything) 的 `3MF/agent-harness`（Apache-2.0）。感谢原作者与贡献者开源相关工作；修改说明与完整许可文本见 [NOTICE](NOTICE)。

## License

MIT © 2026 ThinkArtWork。第三方参考与许可声明见 [NOTICE](NOTICE)。
