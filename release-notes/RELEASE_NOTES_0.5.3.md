# Print3D 0.5.3

> 0.5.3 发布版。集中修复测量可信度、Blender 单位与修复时序、后台作业收尾和工具确认契约；工具面仍为 28 个。

## 修复

| 问题 | 变化 |
|---|---|
| Blender STL 导入把毫米当成米，20 mm 立方体变成 0.02 mm | `blender_post.import_stl` 使用 `global_scale=1.0`；新增真实 Blender 20 mm 导入→导出回归，STL、GLB 和 facts 尺寸一致 |
| `model_fit` / assembly 把测量失败写成 `0.0`，看起来像“刚好接触” | worker 对距离/干涉失败返回 `None` 和 error；工具输出 `measurements_complete`、`needs_evidence` / `unknown`；合法的双 `0.0` 仍表示 contact |
| NaN/Inf 进入尺寸、进度、缩放和超时 | 新增 `numbers.is_finite_number()` / `finite_float()`；`size_mm`、`max_dimension_mm`、`progress`、cloud/local scale、timeout、drawing 等入口统一拒绝非有限值 |
| Blender repair 之后 facts 仍记录修复前状态，失败时 bmesh 可能泄漏 | repair 提前到材质/bounds/facts/warnings 之前；facts 增加 `repaired` / `repair_failed` / `imported` / `original`；`bmesh` 用 `try/finally` 释放 |
| Bambu MQTT 超时与实际等待不一致，publish 失败被忽略 | 统一 `effective_timeout`；拒绝非有限超时；检查 publish 返回码；错误文案使用实际等待时间 |
| `run_drawing(views=...)` 允许列表，实际按字符串逐字符拆分 | 参数收窄为 `str | None`；非字符串返回明确 `invalid_argument` |
| `blender_scene` 的 attach/rollback 可无确认执行写操作 | 带 script/ops 的 attach 需要 `confirm="ATTACH <port>"`；rollback 需要 `confirm="ROLLBACK <asset_id>"`；无脚本 attach 仍是只读探针；执行后 `writes_performed=True` |
| `scene_dispatch` 保留了一段不可达的后台构建分支 | 删除重复分支，统一 `_background_build_work` 和单一 build 路径，显式设置 `rt.runner` |
| tier 过滤会永久替换 `server.tool`，且 `tool_errors` 可能重复包装 | `_ToolRegistrationPolicy` 统一 legacy / tier / annotations，并在退出时恢复 `server.tool`；`tool_errors` 加防重复包装标记 |
| 资产 revision 的 reference/spec/mask 与 manifest record 有两套投影 | 提取 `_store_reference` / `_store_spec` / `_store_mask` / `_build_revision_record`，字段只维护一份 |
| feature report 的 summary/status 逻辑重复，空 feature 列表被误判为通过 | 提取 `_summarise_rows`、`_feature_row`、`_hole_feature_row`、`_wall_feature_row`；空列表为 `not_applicable` |
| 进程等待与取消/超时收尾重复，stdout/stderr 可能未 drain | 提取 `_stop_reason` / `_bounded_outcome`；cancel 优先于 timeout，保持原有输出采集语义 |
| mesh 统计重复 `np.unique` | 复用 unique/inverse，顶点数按唯一顶点计算 |
| wall 统计重复计算分位数，note 与字段含义不一致 | p5/median 一次计算；明确 `p5_wall_mm` 是 5 分位、`min_wall_mm` 是原始最小值 |
| 测试仍使用已弃用的 Starlette `TestClient` | 改用现有 `httpx.ASGITransport`，不升级 Web 依赖 |

## 兼容性

- `blender_scene` 的 `attach` 执行 script/ops 现在必须带 `confirm="ATTACH <port>"`；`rollback` 必须带 `confirm="ROLLBACK <asset_id>"`。只读 attach 探针不需要 confirm。
- `model_fit` / assembly 在测量失败时返回 `needs_evidence` / `unknown`，不再把失败值当 `0.0`；依赖旧“0 即接触”输出的调用方需要区分 `measurements_complete`。
- Blender STL 导入尺寸与项目约定统一为 1 Blender unit = 1 mm；此前用 0.001 缩放的脚本会得到正确的毫米尺寸。
- `slice` 控制值的布尔/0/sentinel 语义保持不变；这次只是把解析规则表驱动化并补测试。
- 工具数量、名称、schema 和 tier 分布不变（core / standard / all = 12 / 26 / 28）。

## 验证

- `ruff check src tests`：通过。
- `python -m compileall -q src tests`：通过。
- `print3d tools --check`：通过，无工具面漂移。
- 全量 pytest（冻结时）：**704 passed / 12 skipped / 0 failed**；包含真实 Blender 20 mm 往返、repair/facts 和 B-04 未知值回归。
- Windows 回归：Windows 10.0.26300 x64 / Python 3.11.18 / Blender 5.3.0，修复仅测试侧 `PosixPath` 模拟后 **702 passed / 14 skipped / 0 failed**；报告见 `windows环境/0.5.3测试报告/`。

## 资产

Windows 回归包：`windows环境/regression-0.5.3/`（wheel、sdist、测试源码、`BUILD-INFO.json`、`SHA256SUMS.txt`、回归步骤）。
