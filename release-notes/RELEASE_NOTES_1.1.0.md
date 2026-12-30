# Print3D 1.1.0

> 2026-12-30 发布候选（**尚未发布**；未创建 tag，未发布到 PyPI / GitHub Releases / npm）。本版为资产平台 P2：把参考图、切片与打印记录接入同一 SQLite 索引与本地看板，并把看板抽屉的导出与切片接通。MCP 工具、参数与确认串不变；当前最新已发布版本仍为 1.0.1。

## 新增

- **索引范围扩展到 P2**：除模型外，参考图（`references/<id>/meta.json` + 原图）、切片记录（`slices/<id>/slice.json`）和 `print.send` 打印记录（`jobs/<id>/job.json`）也从磁盘只读派生进同一索引。ID 不匹配、路径越界或状态未知的坏记录跳过并计入 `skipped`；写工具和 `asset_reindex` 不修改这些来源。模型仍是唯一可写治理的类型。
- **检索与筛选（看板 HTTP API）**：`/api/search`、`/api/facets` 的 `type` 支持 `model`（默认）/ `reference` / `slice` / `print`，`status` 按类型校验（模型 active/archived/trashed，参考图 active，切片 succeeded/failed，打印记录 queued/running/succeeded/failed/cancelled）；facets 返回各类型计数与所选类型的状态分布。非法 `type` 或状态返回 400 参数提示。MCP `asset_search` 保持模型检索，参数与 schema 不变。
- **关联关系**：参考图按 revision 的 `reference` 元数据（`reference_id` 优先，其次 `sha256`）连到模型；切片按 `asset_id` 连模型；打印记录按 `slice_id` 连切片并连到模型。关系可双向查询，只在看板详情与 `/api/detail` 的 `related` 摘要中出现，不新增工具或参数。
- **本地看板**：新增模型 / 参考图 / 切片 / 打印记录四类库（左侧库菜单首项显示「模型」/`Models`，对应 `model` 类型；状态筛选仍保留「全部」/`All`）；看板右上角支持「中文 / English」语言切换（`localStorage` 持久化 + 默认按浏览器语言、多标签页同步，菜单/筛选/抽屉/导出菜单/切片弹窗/toast 即时切换不刷新页面，已填切片参数保留；资产名称、prompt、标签与后端错误信息保持原文）；参考图卡片和抽屉显示原图，切片卡片与抽屉显示源模型缓存缩略图（`/thumb/<slice_id>` 优先返回切片对应 `revision` 的缓存预览，缺失时回退模型最新版本缓存预览，无预览时前端回退字形占位，看板从不现场渲染）；切片与打印记录展示关键元数据、失败原因和可点击的关联记录；模型详情反查引用它的参考图、切片与打印记录。`/api/search`、`/api/facets` 增加 `type`，`/api/detail` 返回 `related` 摘要（省略 `path` 与大字段，模型 `meta` 附 `export_formats` 与 `export_revision`），新增只读参考图路由 `/thumb/<reference_id>` 与切片缩略图路由 `/thumb/<slice_id>`（校验索引中的合法记录与 ID 格式，拒绝路径穿越）。
- **看板多格式导出与自定义切片**：模型详情抽屉的「导出」打开格式菜单，支持 STL、STEP（有 `model.step` 时可选，否则禁用提示；API 无 STEP 返回 404）与 3MF（`POST /api/export` 接受 `format=stl|step|3mf`，默认 `stl`；3MF 由已校验 STL 现场封装为标准 `millimeter` 3MF 并内嵌缓存缩略图，仅用标准库 ZIP/XML，不依赖 lxml，已验证可被 BambuStudio CLI 直接切片）。「切片」弹出切片参数设置窗口，选择就绪目标并设置材料、层高、填充密度/图案、壁层数、顶层/底层数、喷嘴/热床温度与热床板类型；占位符实时显示所选目标的预设默认值（`GET /api/slice/options` 只读接口，30 秒缓存，读取 `inherits` 解析后的 process/filament 预设），留空沿用预设值，PrusaSlicer 目标提示 JSON 参数覆盖不生效。`POST /api/slice` 接受可选 `options`（仅放行 `SliceOptions` 工艺/材料键，拒绝控制键注入；类型与范围在提交任务前同步校验，非法返回 400），任务成功后自动切到「切片」模块并打开新切片详情，失败时提示原因。两个写端点校验 `Host`、同源 `Origin`（无 `Origin` 的本地脚本调用也接受）与 `Content-Type: application/json`，请求体上限 64 KiB；其他写方法返回 405，看板不改模型 manifest、状态或标签。
- **迁移**：索引 schema 由 v2 升至 v3；首次启动自动建表并全量重建索引，只在重建成功后写入版本号。磁盘记录仍是唯一真相，升级不修改模型 manifest、参考图、切片或任务文件；删除 `catalog.db` 仍可随时重建。

## 验证

- macOS（Python 3.13.11、Blender 5.3.0，`PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q`）：**1269 passed / 12 skipped / 0 failed**（213.25 s）。
- `ruff check src`、`print3d tools --check`（core 14 / standard 31 / all 41，0 issues）、版本一致性 2 项与资产平台定向测试（`tests/test_asset_hub.py` 26 项，含中英文词典对称与绑定检查、多格式导出、3MF ZIP/XML 与 `parse_3mf` 回读、切片参数与非法控制键拒绝、`/api/slice/options` 预设默认值、`/thumb/<slice_id>` 源模型缩略图）通过。
- 真实 Chromium（Playwright）看板验证：四类库切换与计数、参考图原图加载、模型→关联记录、切片失败原因、打印失败原因、关联切片跳转、按类型搜索与空态重置均正常；模型抽屉多格式导出（STL 字节与原 `model.stl` 一致、STEP 为真实 ISO-10303-21 文件、3MF 含合法 XML 与内嵌缩略图，无 STEP 模型 STEP 项禁用）与切片参数弹窗（预设占位提示、原生范围校验）发起自定义切片（`layer_height=0.16`、`infill_density=40`、`walls=4`、`material=PETG`），在隔离工作区用真实 BambuStudio 切片成功，页面自动进入「切片」模块并打开新切片详情（详情显示 `0.16 mm` / `40%` / `PETG`），切片列表与详情均加载源模型缩略图，全程 0 JS 报错；导出的 3MF 另经 BambuStudio CLI `--slice` 直接切片成功（exit 0，产出 G-code）。 中英文切换与「模型」菜单经真实 Chromium 实测通过：中文浏览器默认中文且库首项为「模型」，切换英文后菜单/筛选/抽屉/导出菜单/切片弹窗/toast 文案即时变为英文并写入 `localStorage`，刷新保持、跨标签页同步，按浏览器语言首次进入分别默认中/英文，弹窗切语言保留已填参数，英文界面无横向溢出与 JS 报错。
- 性能基准（本机合成工作区：8 个模型 + 200 参考图 + 200 切片 + 300 打印记录，共 714 条）：全量重建约 79 ms；按类型检索中位 0.09–0.22 ms（p95 ≤ 0.24 ms）、空查询 0.07 ms、facets 0.09 ms、详情 0.01 ms、模型关联查询 1.58 ms；单页 12 条搜索响应约 2.3 KB，参考图详情 567 字符。
- 证据链：测试用例 `test_p2_index_search_facets_detail_and_relations`、`test_p2_dashboard_http_search_detail_relations_and_reference_image` 覆盖 P2 索引、迁移、搜索、facets、关联、HTTP 接口、参考图路由与切片缩略图路由；`test_dashboard_export_write_and_guards`、`test_dashboard_export_step_and_3mf_formats`、`test_dashboard_slice_requires_ready_target`、`test_dashboard_slice_write_populates_slice_module`、`test_dashboard_slice_options_and_custom_parameters` 覆盖多格式导出下载、写端点防护、切片参数校验与无就绪目标报错、切片完成后进入切片模块；`test_version_consistency.py` 校验版本同步与发布说明存在。

## 已知问题与范围

- 本版是**发布候选**：未创建 tag，未发布到 PyPI / GitHub Releases / npm；当前最新已发布版本为 1.0.1，发布前安装请固定 1.0.1。
- Windows 回归未在本版重跑；改动为纯 Python / SQLite 与看板 HTML/JS，已由 macOS 全量套件与 Chromium 实测覆盖，跨平台行为待 Windows 回归确认。
- 参考图、切片与打印记录为只读派生记录：`asset_*` 写工具只治理模型，不支持重命名、改标签或改状态；参考图仅支持 `active` 状态，没有标签治理。看板写动作仅限导出模型文件（STL / STEP / 3MF）与发起切片，且切片需要本机 `config.json` 中至少一个就绪的切片目标；看板不改模型元数据。
- 本版不含 Bambu Connect 交接；Bambu LAN 已知问题与 1.0.1 相同，详见 [1.0.1 发布说明](RELEASE_NOTES_1.0.1.md) 与 [1.0.0 发布说明](RELEASE_NOTES_1.0.0.md)。

## 兼容性

- 无新增或修改的 MCP 工具、参数与确认串；工具面仍为 core 14 / standard 31 / all 41，`asset_*` 仍为 7 个；MCP 工具协议载荷不变。看板 HTTP API 新增 `POST /api/export`（可选 `format`）、`POST /api/slice`（可选 `target` 与 `options`）、`GET /api/job?id=` 与只读 `GET /api/slice/options`，缩略图路由 `/thumb/` 支持切片 ID；`print3d asset serve` 的输出由 `readonly: true` 改为 `readonly: false` 与 `writes: ["export", "slice"]`。
- 模型 manifest、工作区目录与写工具行为不变。索引 schema v2 → v3 由首次启动自动迁移并重建；不修改任何磁盘来源记录。
- Python 包、`server.json`、DSH bundle 与 npm 启动器同步为 1.1.0；npm 启动器 `print3d-mcp@1.1.0` 固定 `print3d==1.1.0`。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==1.1.0" print3d init
```

1.1.0 为发布候选，发布前请使用 1.0.1（`print3d==1.0.1` / `print3d-mcp@1.0.1`）。只做切片/打印时去掉 `[cad]`。
