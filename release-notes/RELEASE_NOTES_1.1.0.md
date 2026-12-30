# Print3D 1.1.0

> 2026-12-30 发布候选（**尚未发布**；未创建 tag，未发布到 PyPI / GitHub Releases / npm）。本版为资产平台 P2：把参考图、切片与打印记录接入同一 SQLite 索引与本地看板，并把看板抽屉的导出与切片接通。MCP 工具、参数与确认串不变；当前最新已发布版本仍为 1.0.1。

## 新增

- **索引范围扩展到 P2**：除模型外，参考图（`references/<id>/meta.json` + 原图）、切片记录（`slices/<id>/slice.json`）和 `print.send` 打印记录（`jobs/<id>/job.json`）也从磁盘只读派生进同一索引。ID 不匹配、路径越界或状态未知的坏记录跳过并计入 `skipped`；写工具和 `asset_reindex` 不修改这些来源。模型仍是唯一可写治理的类型。
- **检索与筛选（看板 HTTP API）**：`/api/search`、`/api/facets` 的 `type` 支持 `model`（默认）/ `reference` / `slice` / `print`，`status` 按类型校验（模型 active/archived/trashed，参考图 active，切片 succeeded/failed，打印记录 queued/running/succeeded/failed/cancelled）；facets 返回各类型计数与所选类型的状态分布。非法 `type` 或状态返回 400 参数提示。MCP `asset_search` 保持模型检索，参数与 schema 不变。
- **关联关系**：参考图按 revision 的 `reference` 元数据（`reference_id` 优先，其次 `sha256`）连到模型；切片按 `asset_id` 连模型；打印记录按 `slice_id` 连切片并连到模型。关系可双向查询，只在看板详情与 `/api/detail` 的 `related` 摘要中出现，不新增工具或参数。
- **本地看板**：新增模型 / 参考图 / 切片 / 打印记录四类库；参考图卡片和抽屉显示原图，切片与打印记录展示关键元数据、失败原因和可点击的关联记录；模型详情反查引用它的参考图、切片与打印记录。`/api/search`、`/api/facets` 增加 `type`，`/api/detail` 返回 `related` 摘要（省略 `path` 与大字段），新增只读参考图路由 `/thumb/<reference_id>`（校验索引中的合法记录，拒绝路径穿越与 ID 不匹配）。
- **看板导出与切片**：模型详情抽屉的「导出」与「切片」按钮可用。导出走 `POST /api/export` 下载最新可用版本的 STL（返回 `model/stl`、`Content-Disposition`、`X-Export-Revision`、`X-Export-Sha256`）；切片走 `POST /api/slice`，用本机 `targets` 中已就绪的切片目标（默认第一个就绪目标，可指定 `target`）运行切片，页面轮询 `GET /api/job?id=`，任务成功后自动切到「切片」模块并打开新切片详情，失败时提示原因。两个写端点校验 `Host`、同源 `Origin`（无 `Origin` 的本地脚本调用也接受）与 `Content-Type: application/json`，请求体上限 64 KiB；其他写方法返回 405，看板不改模型 manifest、状态或标签。
- **迁移**：索引 schema 由 v2 升至 v3；首次启动自动建表并全量重建索引，只在重建成功后写入版本号。磁盘记录仍是唯一真相，升级不修改模型 manifest、参考图、切片或任务文件；删除 `catalog.db` 仍可随时重建。

## 验证

- macOS（Python 3.13.11、Blender 5.3.0，`PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q`）：**1266 passed / 12 skipped / 0 failed**（201.03 s）。
- `ruff check src`、`print3d tools --check`（core 14 / standard 31 / all 41，0 issues）、版本一致性 2 项与资产平台定向测试（`tests/test_asset_hub.py`）通过。
- 真实 Chromium（Playwright）看板验证：四类库切换与计数（8 模型 / 1 参考图 / 2 切片 / 3 打印记录）、参考图原图加载、模型→关联记录、切片失败原因、打印失败原因、关联切片跳转、按类型搜索与空态重置均正常；模型抽屉导出下载、发起切片后自动进入「切片」模块并打开新切片详情已在隔离工作区用真实 BambuStudio 切片器验证（源模型关联记录同步出现新切片）。
- 性能基准（本机合成工作区：8 个模型 + 200 参考图 + 200 切片 + 300 打印记录，共 714 条）：全量重建约 79 ms；按类型检索中位 0.09–0.22 ms（p95 ≤ 0.24 ms）、空查询 0.07 ms、facets 0.09 ms、详情 0.01 ms、模型关联查询 1.58 ms；单页 12 条搜索响应约 2.3 KB，参考图详情 567 字符。
- 证据链：测试用例 `test_p2_index_search_facets_detail_and_relations`、`test_p2_dashboard_http_search_detail_relations_and_reference_image` 覆盖 P2 索引、迁移、搜索、facets、关联、HTTP 接口与参考图路由；`test_dashboard_export_write_and_guards`、`test_dashboard_slice_requires_ready_target`、`test_dashboard_slice_write_populates_slice_module` 覆盖导出下载、写端点防护、无就绪目标报错与切片完成后进入切片模块；`test_version_consistency.py` 校验版本同步与发布说明存在。

## 已知问题与范围

- 本版是**发布候选**：未创建 tag，未发布到 PyPI / GitHub Releases / npm；当前最新已发布版本为 1.0.1，发布前安装请固定 1.0.1。
- Windows 回归未在本版重跑；改动为纯 Python / SQLite 与看板 HTML/JS，已由 macOS 全量套件与 Chromium 实测覆盖，跨平台行为待 Windows 回归确认。
- 参考图、切片与打印记录为只读派生记录：`asset_*` 写工具只治理模型，不支持重命名、改标签或改状态；参考图仅支持 `active` 状态，没有标签治理。看板写动作仅限导出模型 STL 与发起切片，且切片需要本机 `config.json` 中至少一个就绪的切片目标；看板不改模型元数据。
- 本版不含 Bambu Connect 交接；Bambu LAN 已知问题与 1.0.1 相同，详见 [1.0.1 发布说明](RELEASE_NOTES_1.0.1.md) 与 [1.0.0 发布说明](RELEASE_NOTES_1.0.0.md)。

## 兼容性

- 无新增或修改的 MCP 工具、参数与确认串；工具面仍为 core 14 / standard 31 / all 41，`asset_*` 仍为 7 个；MCP 工具协议载荷不变。看板 HTTP API 新增 `POST /api/export`、`POST /api/slice`、`GET /api/job?id=`；`print3d asset serve` 的输出由 `readonly: true` 改为 `readonly: false` 与 `writes: ["export", "slice"]`。
- 模型 manifest、工作区目录与写工具行为不变。索引 schema v2 → v3 由首次启动自动迁移并重建；不修改任何磁盘来源记录。
- Python 包、`server.json`、DSH bundle 与 npm 启动器同步为 1.1.0；npm 启动器 `print3d-mcp@1.1.0` 固定 `print3d==1.1.0`。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==1.1.0" print3d init
```

1.1.0 为发布候选，发布前请使用 1.0.1（`print3d==1.0.1` / `print3d-mcp@1.0.1`）。只做切片/打印时去掉 `[cad]`。
