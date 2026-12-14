# Print3D 0.7.2

> 0.7.2 审查报告修复版。针对 2026-12-13 独立审查报告中确认的 11 项问题逐项落地：修复打印闸门缓存身份与查看器面数上限两个功能性问题，收紧 `model_show` / `job_status` 的默认响应体积，并完成 route 就绪探测、任务计数、几何摘要、摆放缓存、参考图编排与打印机 HTTP 连接复用等优化。工具名、既有参数与 `confirm` 字符串不变，默认行为保持兼容。

## 审查报告修复（11 项）

- **F01 紧凑 payload 模式**：新增 `server.payload_mode`（`"full"` 默认 / `"compact"`）。compact 时 MCP 文本块为去缩进 JSON，字段与 `structuredContent` 不变；`model_show` 默认响应文本约 −30%，`capabilities` / `system_status` 等同样受益。
- **F02 `model_show` 默认省略脚本 + 分页**：新增 `include_script`（默认 `False`）、`history_limit`（默认 0 = 全量）与 `include_params`；省略时 payload 带 `script_chars` / `script_hint`、`params_chars` / `params_omitted`、`revisions_total` / `revisions_truncated`。真实大资产默认响应 46,958 → 25,556 与 55,260 → 17,252 字符；`history_limit=2` + `include_params=False` 可到 2.3k 字符。
- **F03 `job_status` 响应模式**：新增 `view`（`"full"` 默认 / `"summary"`）与 `include_result`。summary 把 `result` / `params` / `artifacts` 换成 `result_chars` / `params_chars` / `artifacts_count`；真实 6.5k 字符的大任务响应降到 568 字符。
- **F04 `route` 就绪探测缓存**：新增 `capabilities.probe_readiness(...)`，按配置与解释器身份做 LRU + TTL 缓存；`tools/routing.py` 的 `availability()` 改走该入口。热调用 p50 0.579 → 0.035 ms（约 16×）；独立 `cad.python` 探针 149.3 → 0.025 ms（约 6000×），一次 `route` 的探针调用 5 次 → 1 次；冷启动不变。
- **F05 任务计数轻量化**：`JobStore.counts()` 只读每条记录头部的 `state`，不再实例化完整 `Job`。2000 个任务（小 payload）p50 107.3 → 92.3 ms（1.16×），200 个任务 10.3 → 7.5 ms（1.38×）；100 KB 大 payload 约 1.03–1.05×（`json.loads` 下限），结果与旧实现逐项一致。
- **F06 请求级几何摘要共享**：新增 `GeometryRef`，同一请求内 manifest 校验、打印闸门与切片源哈希共用一次 STL 摘要。100 MB 模型每次请求哈希字节 314.6 → 104.9 MB，`prepare_slice` p50 213.2 → 74.1 ms（约 2.9×），10 MB 17.99 → 7.26 ms。
- **F07 查看器面数预算**：`viewer.entries_within_budget(...)` 优先保留选中版本、再由新到旧填充预算；历史累计面数超限时只嵌入放得下的子集并附 `viewer_skipped_revisions`，不再整体返回 `viewer_error`。真实 264 万面 / 22 版本与 146 万面 / 13 版本资产从不可用恢复为可打开。
- **F08 打印闸门缓存身份**：`_print_gate` 缓存键纳入 `tools/common.py`、`printability.py`、`preview.py`、`mesh.py` 的源码哈希；修改闸门逻辑后不会复用旧结论。
- **F09 摆放计划缓存**：`orientation_plan` 的 24 候选全量结果按「STL 摘要 + 床尺寸 + 相关源码哈希」缓存；重复调用 240 → 38–49 ms（约 5.6×），payload 解析后与冷算相等。
- **F10 参考图编排共享**：新增 `multiview.collect_references(...)`，`model_write` 与 `blender_run` 共用视图校验、单图元数据、artifact 命名与 prompt 补全；两个工具文件净 −65 行，错误文案与两种路径策略（workspace 相对 / blender 允许外部绝对路径）逐字保持，新增 6 个回归测试。
- **F11 打印机 HTTP 连接复用**：一次工具调用内复用一个 HTTP client，并在成功与错误路径都 `close()`；原有 transport / auth / 超时配置逐项保留，一次调用内的请求不再反复建连。

## 性能（macOS 本机基准）

| 场景 | 0.7.1 | 0.7.2 |
|---|---|---|
| `route` 热调用（默认配置） | 0.579 ms | 0.035 ms（约 16×） |
| `route` 热调用（`cad.python` 独立解释器） | 149.3 ms | 0.025 ms |
| `orientation_plan` 重复调用 | ≈240 ms | ≈38–49 ms（约 5.6×） |
| `prepare_slice`（100 MB STL） | 213.2 ms | 74.1 ms（约 2.9×） |
| `JobStore.counts()`（2000 任务） | 107.3 ms | 92.3 ms（1.16×） |
| `model_show` 默认响应（真实大资产） | 46,958 / 55,260 字符 | 25,556 / 17,252 字符 |
| `job_status` 大任务响应 | 6,528 字符 | 4,685（compact）/ 568（summary） |

`model_build`、`model_measure`、切片缓存等 0.7.1 的热路径数字保持不变（本机 `model_build` 预热后约 0.08 s、重复 `model_measure` 约 0.002 s）。

## Token

- 静态上下文 36,151 → 36,840 字符（+689）：新增参数与说明带来；工具 Schema 22,065、instructions 2,245、技能文档 12,530。
- 单次会话采样 19,928 → 19,591 字符（−337），合计 56,079 → 56,431。
- 大响应按需压缩是 0.7.2 的主要省上下文手段：`model_show` 默认省略脚本、`history_limit`/`include_params`、`job_status` summary、`payload_mode="compact"`；全部为显式选项，不改变默认事实数据。

## 行为变化

- `model_show` 默认响应不再包含 `script`（字段仍在，为空字符串）；需要脚本时传 `include_script=True`，响应里会带 `script_chars` 与 `script_hint` 提示。
- `server.payload_mode` 默认为 `"full"`；设为 `"compact"` 时文本块去缩进，`structuredContent` 不变。
- 查看器在历史面数超预算时可能只嵌入子集，并在响应中给 `viewer_skipped_revisions`。
- 打印闸门与特征缓存依赖源码哈希；升级后首次调用会重算（缓存目录 `<workspace>/cache/` 可安全删除）。
- `job_status` 默认仍返回全量 `result` / `params` / `artifacts`；`view="summary"` 与 `include_result=False` 为新增选项。

## 兼容性

- 工具名、已有参数、`confirm` 字符串、返回字段与错误码不变；新增参数与字段均为增量。
- 记录格式与 0.7.1 兼容；无数据迁移。
- macOS / Linux / Windows 均支持；Windows 热解释器池按设计自动禁用，功能等价。

## 验证

- `ruff check src tests`、`ruff format --check src tests`：通过。
- `print3d tools --check`：通过（30 个工具，core 12 / standard 28 / all 30）。
- macOS 全量 pytest（`PRINT3D_REQUIRE_BLENDER=1`）：**951 passed / 12 skipped / 0 failed**（254.38 s），Blender 真机构建与渲染用例全部执行。
- 真实资产基准：查看器恢复、`model_show` / `job_status` 响应体积、`route` / `orientation_plan` / `prepare_slice` / 任务计数均以本机 `.print3d` 下的真实资产与 job 记录实测（数据见上表）。
- Windows 10.0.26300 x64（Python 3.11.18，Blender 5.3.0）全量 pytest：**919 passed / 44 skipped / 0 failed**（376.24 s）；带 `PRINT3D_REQUIRE_BLENDER=1` 同结果（350.29 s），Blender 构建与渲染用例全部执行；`ruff check` / `ruff format --check` 通过；`tools --tier` 为 12 / 28 / 30、`tools --check` 无漂移。
- Windows 重点用例：`test_response_modes.py` 12 passed；`test_viewer.py` / `test_analysis.py` / `test_jobs.py` 34 passed；`test_reference_views.py` / `test_model_tools.py` / `test_blender.py` 82 passed；`test_printer_http.py` / `test_printers.py` / `test_bambu.py` 49 passed；0.7.1 缓存/热池/切片组 20 passed / 23 skipped（Windows 无 POSIX 切片器替身与热池）。
- Windows 手动 MCP 验证：`model_show` 默认 `script=""` + `script_chars` / `script_hint`，`include_script=True` 返回完整脚本；`history_limit=2` 返回最近 2 个 revision 且 revision 总数正确；`include_params=False` 生效；`payload_mode="compact"` 文本去缩进且 `structuredContent` 与 full 一致；`job_status` 的 `view="summary"` 返回字符数；同一进程第二次 `route` 4.4 ms（首次 191.5 ms）；`orientation_plan` 重复调用结果一致；`warm_enabled()` 为 `False`（Windows 设计预期）。
- Windows 未覆盖：真实切片器/打印机、云端生成、Blender GUI attach、代码签名（与回归包口径一致）。
