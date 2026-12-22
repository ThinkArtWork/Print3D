# Print3D 0.9.1

> 2026-12-22 已发布。本版补齐「路线 → 引擎 → 建模」闭环，按 tier 生成并精简连接上下文，并把 3MF 网格读写接进 MCP。tier 分布变为 **14 / 28 / 34**（新增 4 个 `all` 级 3MF 工具），既有工具名与确认串不变。

## 路线 → 引擎闭环

- `route` 现在返回 `recommended_engine`，`next.arguments` 直接带上要传给 `model_write` 的 `engine`；`route.availability` 新增 `parametric` 可用引擎列表。
- 新建资产调用 `model_write` 且不传 `engine` 时，自动使用 route 推荐且已安装的引擎；推荐引擎不可用则退回已安装的默认引擎；没有可用引擎时返回带安装命令的明确错误（`print3d engines install build123d` 或 `engine=` 可选值列表）。
- `route_check` 增加 `engine_mismatch` 提示：传入的引擎与参数化路线不匹配时给出建议。
- 已绑定引擎的资产与显式传 `engine=` 的行为保持不变。

## 就绪探测共享

- 新增 `probe_snapshot`：`route`、`capabilities`、`model_write` 在不同入口复用同一份按配置指纹缓存的 readiness 快照，CAD 与 Blender 各自只探测一次，`route.availability` 与 `capabilities.engines` 的结论一致。
- `route(refresh=True)` 强制绕过缓存重新探测；云端 provider 的可信度仍按调用实时判断。
- 配置身份变化或显式失效会清空快照缓存。

## tier、instructions 与轮询提示

- `core` 从 12 个工具增至 14 个：加入 `route` 与 `job_status`；`standard` 28，`all` 34。
- `server` 的 MCP instructions 按 tier 生成：core 只介绍 core 工具；all 才出现 3MF 与生成工具提示。
- instructions 重写并精简，明确 `route.next.arguments` 的用法、`printability_check` 的 `allow_open=True` 适用边界与 `print_gate`。
- `generate` / `blender_scene` / `printer` / `slice` 的轮询提示统一指向 `job_status(job_id, view="summary")`，终态后再取一次完整结果。
- `route` 的 mesh 路线目标改为 `all`，避免 core 宿主被推荐到未注册的 `mesh_fit`。

## 3MF 网格编辑（新增 4 个工具，`all` 层）

- `mesh_inspect`：读 3MF 的对象统计与孔洞候选（`hole_id`，截面圆拟合启发式）。
- `mesh_compare`：比较两份 3MF 的顶点/面/体积/水密性。
- `mesh_hole_resize`：按 `hole_id` 与 `target_diameter_mm` 调整孔径，写入新文件；确认串 `RESIZE <out_path>`。
- `mesh_repair`：修复几何/法线并写入新文件；确认串 `REPAIR <out_path>`。
- 读取工具只读；写入工具要求 `out_path` 是 workspace 内一个与 source 不同的 `.3mf` 路径，写完后自动重新解析验证；`source` 必须是已存在的 workspace 内 `.3mf`。
- 保留 3MF 元数据、切片器配置、缩略图与 triangle 属性；组件实例的变换只保留、不解释，只有 mesh 对象被编辑。
- 核心解析/编辑代码移植自 CLI-Anything 3MF harness（Apache-2.0，见 NOTICE）；移除了 scipy 依赖，改为无依赖的并查集聚类；新增 `networkx` 运行时依赖。
- 孔洞检测与所有网格操作都有明确的 `honest_limits` 字段，不替代 B-rep 语义或尺寸校验。

## 上下文更省

- 工具描述精简，`list_tools` 移除 JSON Schema 里 pydantic 生成的默认值；instructions 分三档生成并压缩。
- 本机实测（all tier，含新增 4 个 3MF 工具）：静态上下文 22,811 → 19,598 字符，DeepSeek-V3 token 5,955 → 5,247；cl100k base 5,278 → 4,634，o200k base 5,522 → 4,899。
- 不计新增工具时：17,275 字符 / 5,024 DeepSeek token（字符 −24.3%）。

## 安装与诊断

- 缺少 build123d 时 `print3d doctor` 的 `cad` 检查由 `fail` 改为 `warn`：核心安装只做切片/打印时 `doctor` 仍为 `ok`，并给出 `print3d engines install build123d` 的修复命令。
- `print3d init` 的 next 提示改为先看 `print3d capabilities` / `print3d engines`，并说明 API key 只在云端生成时需要。
- README 与 MANUAL 更正：uvx 临时环境的缓存被清理或规格变化后不会保留建模引擎；`doctor` 的 `cad` 检查只覆盖 build123d；模型引擎按需安装。

## 兼容性

- tier 分布 **14 / 28 / 34**；`route` 响应新增 `recommended_engine` 与 `availability.parametric`；`route` 新增 `refresh` 参数。
- 新建资产的 `model_write` 不传 `engine` 时可能改用 route 推荐的已安装引擎（默认引擎可用时行为不变）。
- 新增 4 个 3MF 工具；既有工具名与确认串不变；`route` 新增 `refresh` 参数。
- 新增运行依赖 `networkx>=3`。

## 验证

- macOS 全量 `PRINT3D_REQUIRE_BLENDER=1 pytest -q`：**1240 passed / 12 skipped / 0 failed**（3MF 集成与 tier 更新后；186.55 s）。
- `ruff check src`、`print3d tools --check`（34 个工具）：通过。
- 本轮只在 macOS 验证，未重跑 Windows 回归。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==0.9.1" print3d init
```

只做切片/打印时用 `print3d==0.9.1`（不含 CAD 依赖）。npm 启动器：`npx -y print3d-mcp@0.9.1`。
