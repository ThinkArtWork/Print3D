# Print3D 0.7.0

> 0.7.0 功能版。新增装配接口判定与验收检查点，把「测到了什么」和「设计要求是什么」分开；同时缩减默认上下文占用：预览默认只内联一张图、工具 schema 去掉冗余标题、资产资源上限降到 20 条。工具名不变，已有调用保持兼容。

## 新增

| 能力 | 变化 |
|---|---|
| 装配接口判定 | `model_assembly` 新增 `pairs=[{id, a, b, min_gap_mm, allow_overlap, required}]`：互穿且未 `allow_overlap` → `fail`，间隙小于 `min_gap_mm` → `fail`，`required=false` 只记 warning。`a`/`b` 可用 `asset_id` 或 `asset_id@revision`，也可传列表：间隙取所有组合最小值、干涉体积求和、任一组合互穿即 `fail`。未列出的关系只测量、不判定。 |
| 验收检查点 | 带 spec 的 `model_build` 成功后把验收结果写入该 revision：spec 哈希、状态、`blocking`/`complete`、逐项状态与剩余证据。spec 后续被改动时检查点自动判定为 stale。`blender_scene(action="inspect")` 回显 `validation`、`validation_stale` 与原因。`slice(require_checkpoint=True)` 拒绝没有新鲜通过检查点的 revision，并在切片记录的 `source` 里留下检查点状态。 |
| 预览内联控制 | `model_preview(attach="iso"|"all"|"none")`：默认 `iso` 只内联一张图，`all` 返回全部视图与概念图，`none` 只给路径；图片始终写入 `cache/previews/`。`model_likeness` 同样支持 `attach`，响应新增 `images_attached`。 |
| 单动词查询 | `blender_scene(action="ops", op="bevel")` 返回该动词的完整参数、示例与用法；不带 `op` 时只列 `verb` + `summary`，不再一次返回全部参数表。 |
| Blender attach 快照 | 带脚本的 `blender_scene(action="attach")` 执行前先把当前场景保存为 `.blend` 快照，并在结果中返回 `snapshot` 路径，便于回退与复现。 |

## 其他变化

- 工具 JSON Schema 去掉 pydantic 生成的 `title` 键；30 个工具的 schema 合计约 10k 字符，每次请求都随工具列表发送。
- MCP instructions 精简，并修正三处与工具面不符的描述：`model_validate` 不再声称有 `record=` 参数（检查点由 `model_build` 自动写入）、发送打印改为指向 `send`（`printer` 没有 `print` action）、`route` 归为只读工具而不是带 listing action 的分派工具。
- 壁厚估计新增 `p50_mm` / `max_mm` 分位数；`printability_check` 增加 `honest_limits`，说明射线采样与 45° 悬垂估计的边界。
- `print3d://assets` 资源从最近 100 个资产降到 20 个，手册同步说明按需读取。
- `ruff format` 与 `ruff check src tests` 全绿；新增 schema `title` 剥离与 `slice(require_checkpoint=True)` 的回归断言。

## 兼容性

- 工具名、已有参数与 `confirm` 字符串不变；`pairs`、`require_checkpoint`、`attach`、`op`、`snapshot` 都是新增项，不传时行为与 0.6.2 一致。
- 默认 `model_preview` 只内联 iso 一张图：依赖「预览返回四张图 + 概念图」的调用需要显式传 `attach="all"`。
- `print3d://assets` 默认只列最近 20 个资产；需要更多时用 `asset(action="list")` 或 `print3d://assets/{asset_id}`。
- 记录格式向后兼容：旧 revision 没有 `validation` 字段时按「无检查点」处理，`require_checkpoint=True` 会拒绝。

## 验证

- `ruff check src tests`：通过。
- `ruff format --check src tests`：通过。
- `print3d tools --check`：通过，工具面与文档一致（core 12 / standard 28 / all 30）。
- macOS 全量 pytest（`PRINT3D_REQUIRE_BLENDER=1`）：**818 passed / 12 skipped / 0 failed**（183.91s），跳过项均为 Windows 专用用例；Blender 5.3 真机构建与渲染用例全部执行。
- Windows 10 x64 全量 pytest（Python 3.11.18 / Blender 5.3.0）：**816 passed / 14 skipped / 0 failed**（普通 334.98s，Blender 闸门 305.88s）；skip 集合与 macOS 不同，判定标准是 0 failed。0.7.0 重点用例（装配 `pairs`、检查点与 stale、`slice(require_checkpoint=True)`、`attach` 模式、单动词 `ops`、schema 无 `title`）全部通过；Blender benchmark 20/20 ok、20/20 watertight。
