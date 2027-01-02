# Print3D 1.1.0

> 2027-01-03 发布。本版把参考图、切片与打印记录接入同一 SQLite 索引与本地看板，看板新增多格式导出、自定义切片、中英文切换、打印机管理与发送/重打，并打通 Bambu Connect 移交链路（已在 Bambu Lab A1 上完成从切片到物理打印的全链真机验证）。同时修复 Bambu Studio 切片床温回退、动态流量校准与热床调平不生效、看板切片选项加载慢与 FreeCAD 在 macOS 上破坏应用签名等问题。MCP 工具、参数与确认串不变。

## 新增

- **索引范围扩展到 P2**：除模型外，参考图（`references/<id>/meta.json` + 原图）、切片记录（`slices/<id>/slice.json`）和 `print.send` 打印记录（`jobs/<id>/job.json`）也从磁盘只读派生进同一索引。ID 不匹配、路径越界或状态未知的坏记录跳过并计入 `skipped`；写工具和 `asset_reindex` 不修改这些来源。模型仍是唯一可写治理的类型。
- **检索与筛选（看板 HTTP API）**：`/api/search`、`/api/facets` 的 `type` 支持 `model`（默认）/ `reference` / `slice` / `print`，`status` 按类型校验（模型 active/archived/trashed，参考图 active，切片 succeeded/failed，打印记录 queued/running/succeeded/failed/cancelled）；facets 返回各类型计数与所选类型的状态分布。非法 `type` 或状态返回 400 参数提示。MCP `asset_search` 保持模型检索，参数与 schema 不变。
- **关联关系**：参考图按 revision 的 `reference` 元数据（`reference_id` 优先，其次 `sha256`）连到模型；切片按 `asset_id` 连模型；打印记录按 `slice_id` 连切片并连到模型。关系可双向查询，只在看板详情与 `/api/detail` 的 `related` 摘要中出现，不新增工具或参数。
- **本地看板**：新增模型 / 参考图 / 切片 / 打印记录四类库（左侧库菜单首项显示「模型」/`Models`，对应 `model` 类型；状态筛选仍保留「全部」/`All`）；看板右上角支持「中文 / English」语言切换（`localStorage` 持久化 + 默认按浏览器语言、多标签页同步，菜单/筛选/抽屉/导出菜单/切片弹窗/toast 即时切换不刷新页面，已填切片参数保留；资产名称、prompt、标签与后端错误信息保持原文）；参考图卡片和抽屉显示原图，切片卡片与抽屉显示源模型缓存缩略图（`/thumb/<slice_id>` 优先返回切片对应 `revision` 的缓存预览，缺失时回退模型最新版本缓存预览，无预览时前端回退字形占位，看板从不现场渲染）；切片与打印记录展示关键元数据、失败原因和可点击的关联记录；模型详情反查引用它的参考图、切片与打印记录。`/api/search`、`/api/facets` 增加 `type`，`/api/detail` 返回 `related` 摘要（省略 `path` 与大字段，模型 `meta` 附 `export_formats` 与 `export_revision`），新增只读参考图路由 `/thumb/<reference_id>` 与切片缩略图路由 `/thumb/<slice_id>`（校验索引中的合法记录与 ID 格式，拒绝路径穿越）。
- **看板多格式导出与自定义切片**：模型详情抽屉的「导出」打开格式菜单，支持 STL、STEP（有 `model.step` 时可选，否则禁用提示；API 无 STEP 返回 404）与 3MF（`POST /api/export` 接受 `format=stl|step|3mf`，默认 `stl`；3MF 由已校验 STL 现场封装为标准 `millimeter` 3MF 并内嵌缓存缩略图，仅用标准库 ZIP/XML，不依赖 lxml，已验证可被 BambuStudio CLI 直接切片）。「切片」弹出切片参数设置窗口，选择就绪目标并设置材料、层高、填充密度/图案、壁层数、顶层/底层数、喷嘴/热床温度与热床板类型；占位符实时显示所选目标的预设默认值（`GET /api/slice/options` 只读接口，读取 `inherits` 解析后的 process/filament 预设），留空沿用预设值，PrusaSlicer 目标提示 JSON 参数覆盖不生效。`POST /api/slice` 接受可选 `options`（仅放行 `SliceOptions` 工艺/材料键，拒绝控制键注入；类型与范围在提交任务前同步校验，非法返回 400），任务成功后自动切到「切片」模块并打开新切片详情，失败时提示原因。
- **看板打印机管理、发送打印与重新打印**：顶栏右侧（中英文切换旁）新增「打印机」按钮，管理弹窗列出已配置打印机（协议、型号、地址、在线状态），支持新增、编辑、删除；表单提供 Bambu LAN、Klipper（Moonraker）、OctoPrint、PrusaLink 四种协议，每种协议只收一项凭据（Bambu LAN 访问码须配序列号；Moonraker/OctoPrint API key；PrusaLink 密码）。凭据值永不回显，列表只显示来源（`secrets.json` 文件 / 环境变量 / 未配置）；文件凭据以 `0600` 原子合并写入 `secrets.json` 的 `printers.<id>.<role>`，环境变量 `PRINT3D_PRINTER_<ID>_<ROLE>` 优先且拒绝写文件凭据；已有文件凭据时改地址或删除后重加必须重新输入凭据。切片抽屉新增「打印」按钮（最右、独立描边样式），弹出选择打印机并显示各自状态：已知离线时提示先连接（服务端仍预检拒绝），未知或检测中不阻塞提交，未配置打印机时引导去配置。打印记录抽屉新增「重新打印」：同一 G-code 再发一次，跳过幂等标记但保留每打印机锁、源模型校验与状态预检。发送走 `POST /api/send`，复用 MCP `printer(action="send")` 实现；任务终态后看板自动重新索引并打开新打印记录。新增只读 `GET /api/printers`、`GET /api/printer-status`、`GET /api/job` 与写端点 `POST /api/send`、`POST /api/printer-save`、`POST /api/printer-remove`。
- **Bambu Connect 移交链路**：Bambu LAN 发送改为把切片结果打包为完整切片工程结构的 `gcode.3mf`（`Metadata/slice_info.config`、`Metadata/model_settings.config`、`Metadata/project_settings.config` 三件套 + 五张 plate 缩略图 + `filament_sequence.json` + gcode md5 + `_rels`，字段从 G-code 头解析），写入切片目录后通过官方 URL scheme `bambu-connect://import-file` 移交 Bambu Connect。未安装 Connect 时发送被拒并给出安装指引；移交成功的打印记录标注「已移交 Bambu Connect·待打印机执行」。已在 Bambu Lab A1 上验证「Print3D 切片 → 移交 → Connect 导入 → 发送打印机 → 物理打印完成」全链。
- **床温默认与 Bambu Studio 切片修复**：`SliceOptions.resolved()` 在既未给 `bed_temp` 也未给 `material` 时默认 65 °C（`MATERIAL_TEMPS` 的 PLA/PLA+ 同步 60→65）；`slicer_profiles.prepare_profiles` 对 Bambu Studio 目标在无任何床温覆盖时补全全部床温键为 65，显式 `bed_temp` 或材料映射优先；看板切片表单热床温度可手动覆盖、留空占位显示 65。修复 Bambu Studio 预设 `include` 模板未物化导致 A1 启动段退回极简 `G28`、动态流量校准与热床调平不生效的问题：`prepare_profiles` 解析同目录 include 模板并入私有 machine 副本（leaf 显式键优先）。
- **看板切片选项 SWR 缓存**：`GET /api/slice/options` 改为 stale-while-revalidate（过期即返回旧 payload，单后台线程重建，失败保留旧缓存），`Dashboard.start()` 启动时预热；只有从未建过缓存的首次调用才同步构建，请求路径绝不探测切片器。
- **FreeCAD（macOS）签名保护**：`freecad_worker.py` 在任何标准库 import 之前设置 `sys.dont_write_bytecode = True`，阻止 FreeCAD 26.3.0 内嵌 Python 向签名 `.app` 包写入 `.pyc` 破坏代码签名（上游 FreeCAD issue #33858，预计 26.3.1 修复）；新增 AST 回归测试确保该赋值始终位于标准库 import 之前。
- **稳定性与安全修复**：看板错误响应在 Windows 上补齐 `Connection: close` 与有界请求体排空，修复 keep-alive 复用死连接与 RST 吞 400；索引重建对坏记录与 BOM 容错、关联增量刷新、参考图即时入库；`POST /api/send` 严格布尔 `force`、超大整数 400、换源/重加前清除旧文件凭据；适配器异常脱敏；看板旧响应与双击提交防护、加载更多增量渲染、打印/重打弹窗双语；Bambu Connect 3MF 原子写入、XML 属性转义与喷嘴回退。
- **迁移**：索引 schema 由 v2 升至 v3；首次启动自动建表并全量重建索引，只在重建成功后写入版本号。磁盘记录仍是唯一真相，升级不修改模型 manifest、参考图、切片或任务文件；删除 `catalog.db` 仍可随时重建。

## 验证

- **macOS 全量回归**（Python 3.13.11、Blender 5.3.0、FreeCAD 26.3.0，`PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q`）：**1270 passed / 12 skipped / 0 failed**（238.97 s，提交 `1498c43`）。
- **Windows x64 回归**（`win-realw`）：1.1.0 独立验收 **21 passed / 0 failed / 0 skipped**（P2 15 项 + 看板打印机管理/发送/重打 6 项，46.22 s）；Bambu Connect 结构修复后验收 **32/32**；真实 Edge（Playwright）覆盖四类库、中英切换、关联、导出、自定义切片、打印机管理与发送/重打全流程；真实 Bambu Studio 切片（HTTP 与 Edge 各 125 层 / 417,391 B G-code，SHA 一致）。
- **Bambu A1 真机**：Print3D 切片 → `gcode.3mf` 移交 → Bambu Connect 导入 → 发送打印机 → 物理打印完成；动态流量校准与热床调平经 Connect 生效。首打因 Bambu Studio 内置启动段回退 35 °C 床温导致 PLA 脱板，修复为默认 65 °C 后重打成功。
- **静态检查**：`ruff check src`、`print3d tools --check`（core 14 / standard 31 / all 41，0 issues）、版本一致性 2 项与资产平台定向测试通过。
- **真实 Chromium（Playwright）看板验证**：四类库切换与计数、参考图原图加载、模型→关联记录、切片失败原因、打印失败原因、关联切片跳转、按类型搜索与空态重置均正常；模型抽屉多格式导出（STL 字节与原 `model.stl` 一致、STEP 为真实 ISO-10303-21 文件、3MF 含合法 XML 与内嵌缩略图，无 STEP 模型 STEP 项禁用）与切片参数弹窗发起自定义切片（`layer_height=0.16`、`infill_density=40`、`walls=4`、`material=PETG`），在隔离工作区用真实 BambuStudio 切片成功，页面自动进入「切片」模块并打开新切片详情（`0.16 mm` / `40%` / `PETG`）；导出的 3MF 另经 BambuStudio CLI `--slice` 直接切片成功。中英文切换与「模型」菜单经真实 Chromium 实测通过（刷新保持、跨标签页同步、弹窗切语言保留已填参数、英文界面无横向溢出与 JS 报错）。
- **性能基准**（本机合成工作区：8 个模型 + 200 参考图 + 200 切片 + 300 打印记录，共 714 条）：全量重建约 79 ms；按类型检索中位 0.09–0.22 ms（p95 ≤ 0.24 ms）、空查询 0.07 ms、facets 0.09 ms、详情 0.01 ms、模型关联查询 1.58 ms；单页 12 条搜索响应约 2.3 KB，参考图详情 567 字符。看板 `/api/slice/options` 过期窗口调用由约 850 ms 降至约 5 ms，启动预热后首点约 8 ms。

## 已知问题与范围

- **Bambu LAN 直连限制**：A1 固件拒绝第三方直连 MQTT `project_file`（`0500-4003` / `84033543`），官方通道为 Bambu Connect 深链移交；X1 / P1 未验证；`cancel` 未做真机验证；`printer(action="probe_slots")` 对 Bambu 返回结构化不可用提示，槽位用 `printer(action="save")` 维护。PrusaLink 仍只有模拟测试。完成完整真机打印验证的硬件为 Snapmaker U1 与 Bambu Lab A1（经 Bambu Connect）。
- 参考图、切片与打印记录为只读派生记录：`asset_*` 写工具只治理模型，不支持重命名、改标签或改状态；参考图仅支持 `active` 状态，没有标签治理。看板写动作仅限导出模型文件（STL / STEP / 3MF）、发起切片、发送打印/重新打印与打印机增删改，且切片需要本机 `config.json` 中至少一个就绪的切片目标；看板不改模型元数据、状态或标签。
- FreeCAD 26.3.0 上游缺陷的长期方案是升级到含修复的 26.3.1+；本版仅在 Print3D worker 侧阻止写字节码，FreeCAD GUI 自身启动仍可能写 `.pyc`。
- 文档与测试中的计数（工具数、用例数）以实际命令输出为准。

## 兼容性

- 无新增或修改的 MCP 工具、参数与确认串；工具面仍为 core 14 / standard 31 / all 41，`asset_*` 仍为 7 个；MCP 工具协议载荷不变。
- 看板 HTTP API 新增 `POST /api/export`（可选 `format`）、`POST /api/slice`（可选 `target` 与 `options`）、`GET /api/job?id=`、只读 `GET /api/slice/options`，以及打印机管理/发送端点 `GET /api/printers`、`GET /api/printer-status`、`POST /api/send`、`POST /api/printer-save`、`POST /api/printer-remove`；缩略图路由 `/thumb/` 支持切片 ID；`print3d asset serve` 的输出由 `readonly: true` 改为 `readonly: false` 与 `writes: ["export", "slice", "print", "printer"]`。
- 模型 manifest、工作区目录与写工具行为不变。索引 schema v2 → v3 由首次启动自动迁移并重建；不修改任何磁盘来源记录。
- Python 包、`server.json`、DSH bundle 与 npm 启动器同步为 1.1.0；npm 启动器 `print3d-mcp@1.1.0` 固定 `print3d==1.1.0`。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==1.1.0" print3d init
```

只做切片/打印时去掉 `[cad]`；也可用 npm 启动器 `npx -y print3d-mcp serve --stdio`（`print3d-mcp@1.1.0`）。
