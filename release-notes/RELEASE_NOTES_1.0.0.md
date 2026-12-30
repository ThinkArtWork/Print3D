# Print3D 1.0.0

> 2026-12-30 已发布。本版加入资产平台（Asset Hub），并完成一轮面向发布的质量、稳定性、性能与上下文成本优化。工具面变为 core 14 / standard 31 / all 41。
>
> 2026-12-30 修订：Bambu Connect 交接未随 1.0.1 落地，仍为待办；1.0.1 仅修复看板缩略图并更新 README 展示图，详见 [1.0.1 发布说明](RELEASE_NOTES_1.0.1.md)。

## 资产平台（Asset Hub）

- 新增 7 个资产工具：`asset_list`、`asset_search`、`asset_detail`、`asset_status`、`asset_tag`、`asset_rename`、`asset_reindex`；其中前三个在 `standard` 及以上提供，其余治理工具在 `all` 提供。已有工具名、schema 与确认串不变。
- 磁盘 manifest 仍是唯一真相：新增可重建的 SQLite 索引（`catalog.db`）与 FTS5 中英文全文检索，覆盖名称、标签与 prompt；索引缺失或损坏时可通过 `asset_reindex` 从 manifest 重建。
- 状态管理：`active` / `archived` / `trashed` 三种状态；受控标签词表校验；记录出处时间线与索引元数据。所有写入先落 manifest 再更新索引。
- 只读 Web 看板：`print3d asset serve` 仅绑定 `127.0.0.1`，校验 `Host` 头以防 DNS rebinding；提供检索、分面筛选、详情抽屉、缩略图与查看器入口；`/api/detail` 只返回页面所需的展示字段，不返回本机路径与构建日志。
- 文档新增手册 §10「资产平台（Asset Hub）」，含生命周期、搜索语法、标签/状态规则与看板使用方式。

## 稳定性与安全修复

- 索引迁移与首次建表使用跨进程文件锁，建表、扫描与替换在同一事务内完成（`BEGIN IMMEDIATE`），并发启动不再互相破坏 schema 或重复写索引。
- 检索输入的 `LIKE` 通配符（`%`、`_`、`\`）会被转义，避免用户搜索词被当成模式或造成全表扫描。
- 游标分页增加上限与非法值校验，超限或非法 cursor 返回 `invalid_argument`，不再触发深翻页或异常 SQL 行为。
- Web 初始状态 JSON 对 `<` 转义，避免资产名称/标签中的 `</script>` 等内容突破脚本块；看板对动态文本统一做 HTML 转义；响应带 `X-Content-Type-Options: nosniff`，API 与页面按用途设置 `Cache-Control`。
- `Host` 校验覆盖带端口与非法端口形式；`asset_detail` 等工具恢复只读注解（`readOnlyHint` / `idempotentHint` 等），不再被通用包装器覆盖。
- 查询投影只读取当前页所需的 JSON 元数据，避免全量匹配行参与排序与物化；索引缺失时返回明确错误与重建提示。
- `printer(action="probe_slots")` 修复：Bambu 适配器补上 `filament_slots()`，按既有适配器契约抛出结构化 `AdapterUnavailable`（提示用 `printer(action="save")` 手工维护槽位），不再抛 `AttributeError`，也不会清空手工配置的槽位表；新增 `test_filament_slots_raises_adapter_unavailable` 回归用例。

## 更快、更省上下文

- 5 个资产相关核心文件（`catalog.py`、`catalog_service.py`、`tools/assets_hub.py`、`web/server.py`、`web/dashboard.html`）合计 1831 → 1511 行（−17.48%）；其中 Python 部分 1217 → 994 行（−18.32%）。
- 本地基准（3 次中位数，对比优化前提交）：默认资产检索 15.22 → 0.11 ms（**141.8×**），短词检索 15.86 → 0.12 ms（**132.5×**），标签筛选检索 15.50 → 0.13 ms（**123.0×**），宽泛 FTS 18.88 → 1.88 ms（**10.1×**）；按 ID 精确检索 0.44 → 0.03 ms；分面统计 12.19 → 13.26 ms（0.92×，轻微回退）；详情 0.017 ms 基本不变。
- 资产工具组的协议载荷（工具描述 + 输入 schema）从 3330 字符 / 793 token 降到 2571 字符 / 641 token（**−19.17%**）；连同资产相关 instructions 的增量上下文从 3861 字符 / 930 token 降到 2998 字符 / 758 token（**−18.49%**）。
- `all` 层 41 个工具的协议载荷从 21,592 字符 / 5,329 token 降到 20,833 字符 / 5,177 token；工具加 instructions 总量从 5,748 → 5,576 token。

## 文档与测试

- 修正 README / 手册中 `Cache-Control`、`Host` 校验、资产平台写入说明与工具分层的旧口径；中英手册计数统一为 1.0.0 的 14 / 31 / 41，并保留 0.9.1 发布版 14 / 28 / 34 的历史说明。
- 新增资产并发初始化、迁移、`LIKE` 转义、游标边界、Web `Host` 与详情投影、只读注解与版本一致性等回归用例。
- 验证：macOS 全量 `PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q` **1259 passed / 12 skipped / 0 failed**（237.01 s；Blender 5.3.0 实机用例开启）、`ruff check src`、`print3d tools --check`（41 个工具）通过。Windows 11 x64 回归基于发布候选提交 `a90d2e7`：无 Blender gate **1200 passed / 71 skipped / 0 failed**（382.58 s），Blender 5.3.0 gate **1218 passed / 53 skipped / 0 failed**（416.52 s），`ruff check src` 与工具检查通过。Windows 回归期间定位的 `probe_slots` 补丁与 8 个测试夹具修复详见下节；补丁合入最终 1.0.0 代码后，macOS 全量复跑 **1260 passed / 12 skipped / 0 failed**。

## Windows 回归与真机补验

- Windows 11 x64（Python 3.13.18、Blender 5.3.0）首轮回归 8 个失败均定位为测试夹具/环境问题：cp936 下写出的无编码 shebang 在非 ASCII 路径解释器中触发 `SyntaxError`，以及便携版 Blender 未加入 PATH 导致 `mesh_fit` 不可用；产品行为本身正确。修复测试夹具后第二轮全绿：无 Blender gate **1200 passed / 71 skipped / 0 failed**（382.58 s），Blender 5.3.0 gate **1218 passed / 53 skipped / 0 failed**（416.52 s）；`ruff check src`、`print3d tools --check` 与版本检查通过。
- Bambu Lab A1 真机补验（Windows）：MQTT/TLS 认证、状态读取、Bambu Studio 无头切片、FTPS 上传与 LAN 发送握手通过；直接启动打印被 A1 固件拒绝（`0500-4003`），物理打印未完成。`probe_slots` 修复在真机上返回结构化 `adapter_unavailable`；`pytest tests/test_bambu.py tests/test_printer_tools.py` 91 项通过，ruff 全绿。
- 上述 `probe_slots` 补丁（`src/print3d/bambu.py`、`tests/test_bambu.py`）已原样合入最终 1.0.0 代码；合入后 macOS 全量复跑 **1260 passed / 12 skipped / 0 failed**。

## 已知问题与验证边界

- **Bambu LAN**：已在 Bambu Lab A1 上验证 MQTT/TLS 认证、状态读取、Bambu Studio 无头切片、FTPS 上传和 LAN 发送握手；**物理打印尚未完成**，`cancel` / `flow_calibrate` 未做真机验证，X1 / P1 未验证。A1 固件要求第三方 LAN 打印任务经 Bambu Connect 启动，当前版本直接发送的启动请求会被固件拒绝（`0500-4003`）；Bambu Connect 交接计划在 1.0.1 实现。

## 兼容性

- 新增 7 个 `asset_*` 工具；`core` 仍为 14，`standard` 28 → 31，`all` 34 → 41。既有工具名、输入 schema 与确认串不变。
- 已有工作区的 `catalog.db` 在首次打开时自动补齐新表结构，无需手工迁移；索引可随时从 manifest 重建。建议升级前照常备份工作区。
- 版本口径升级为 1.0.0（语义化版本）；Python 包、`server.json`、DSH bundle 与 npm 启动器版本保持同步。npm 启动器 `print3d-mcp@1.0.0` 固定 `print3d==1.0.0`。
- `README` 与手册已同步为 1.0.0 已发布口径；npm 启动器 `print3d-mcp@1.0.0` 固定 `print3d==1.0.0`。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==1.0.0" print3d init
```

只做切片/打印时用 `print3d==1.0.0`（不含 CAD 依赖）。npm 启动器：`npx -y print3d-mcp@1.0.0`。
