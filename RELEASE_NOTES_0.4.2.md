# Print3D 0.4.2 发布说明

0.4.1 未对外发布；0.4.2 于 **2026-12-07** 发布，包含 0.4.1 的全部内容，并补齐 0.4.2 计划的 Agent 集成面。

## 新增

- **`design_rules` 工具**：按 FDM / 树脂返回带出处的厂商设计下限。默认只返回 `value_source: "source"` 的规则（FDM 来自 Prusa Knowledge Base，树脂来自 Formlabs Form 4 设计规格）；内部保守默认值以 `withheld` 计数隐藏，`include_defaults=true` 才返回。只读，不改模型。
- 工具分层计数更新：core 12 / standard 26 / all 28。

## 装配接触图与报告批注

- 新工具 `model_assembly(parts=[{asset_id, revision}], gap_mm=0.2)`：2–6 个已建 part 两两用 STEP B-rep 距离测量，返回接触图（`contact` / `interference` / `clear` / `unknown`）、最小距离、公共体积与总判决；缺 STEP 返回 `needs_evidence`。工具面 **28**（core 12 / standard 26 / all 28）。
- `model_report(note=..., compare_revision=...)`：报告写入人工批注，并可对两个已建 revision 生成 before/after 表（包围盒、体积、三角面、壁厚 p5、可打印性分数、watertight 与差值）。

## 0.4.2 计划内已落地

- **MCP resources / prompts**：`print3d://printers`、`print3d://assets`、`print3d://assets/{id}`、`print3d://jobs/{id}`、`print3d://capabilities` 只读资源；`design_part`、`review_print`、`repair_print`、`choose_recipe` 提示词。
- **客户端与分发**：`print3d install-mcp`（Claude Desktop / Cursor / Gemini CLI / Windsurf / Claude Code / Codex，默认 dry-run、写前备份、可 `--remove`）、`.mcpb` 打包、非 root Dockerfile。
- **配方与 skill**：5 个内置配方；`print3d-design`、`print3d-blender` skill 可安装。
- **切片器**：PrusaSlicer（`--load`）与 Bambu Studio（Orca 兼容 CLI）适配；Bambu JSON preset 沿 `inherits` 合并、Prusa `.ini` 读 `bed_shape`。

## 继承自 0.4.1

- Blender 4.2+ 版本契约、Cycles 四视图、`scene.blend`、`facts.json`、spec 证据链、失败 revision 治理、`model_preview(quality="render")`。
- 工具面收敛为 7 个分组工具，19 个旧名保留可调用但不再列出。
- `blender_scene` 增加 `rollback` / `inspect` / `attach`；attach 使用 token + 回环 + 身份校验，拒绝非 Print3D bridge。
- 渲染缓存按 STL + 参数 + Blender 版本命中；`print3d-blender` skill 含 4 个已验证模板。
- Windows wheel 安装态 bundle 修复、原子写共享冲突重试、job 启动失败状态修复。

## 验证

- 本地全量：489 passed / 12 skipped；`ruff check src tests` 通过。
- Blender 5.3 benchmark 20/20，watertight 20/20。
- Windows 10/11 x64 回归：**488 passed / 13 skipped / 0 failed**（501 收集），`doctor` ok 6 / warn 3 / fail 0；GUI attach 正向与错误 token/关闭 bridge 负向均通过；见 `windows环境/regression-0.4.2/REPORT.md`。
- 未覆盖：AMS 多色实机、真实打印；这两项在硬件到位后补测。

## 发版包

- 验收用 wheel：`print3d-0.4.2-py3-none-any.whl`，sha256 `b4e59ece…c137`（Windows 回归即基于此包）。
- 发版前按新 README 重建：wheel sha256 `f625bb05e5aa19dc8eced21bcaf656099105c58039fc0d0659258289cca855ac`，sdist sha256 `8d226055ce981eb127d68f1e546908512e9e85994325848d0a3a9154c65b244a`。
- 重建与验收包的差异经逐文件 sha256 对比：代码、skill、模板完全一致，仅 `METADATA`（嵌入的 README 全文）与 `RECORD` 不同；Windows 回归结论对发版包仍然成立。
- 发布渠道：GitHub Release、PyPI、npm（`print3d-mcp@0.4.2`）均已发布；PyPI/npm 安装均已验证（`uvx --from print3d==0.4.2 print3d version`、`npx -y print3d-mcp version` → 0.4.2）。

## 兼容性

- Python 3.11+；macOS / Linux / Windows 10/11 x64。
- Blender 可选，需要 4.2+。
- 0.4.0 → 0.4.2 无配置迁移；旧工具名仍可调用。
