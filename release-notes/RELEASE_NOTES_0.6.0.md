# Print3D 0.6.0

> 0.6.0 功能版。新增 `route` 建模路线判断、`model_split` 平面切件/装配销孔、多视图生成与多参考图追溯；同时包含 0.5.4 的生成资产恢复修复。工具面从 28 个增加到 30 个。

## 新功能

| 能力 | 变化 |
|---|---|
| `route` 路线判断 | 在任何建模前按验收方式、可分解性、参考图、可编辑性、尺寸是否已知和本机可用能力，给出 parametric / blender / cloud / mesh / step / hybrid 建议、原因、不可用项、下一步调用和可传给 `model_write` / `blender_scene` 的 `route=` 记录。只读，不建模型、不写文件。 |
| `model_split` 切件 | 对一个已构建的 build123d revision 做 1–3 个平面切，支持 `gap_mm` 间隙和同轴 dowel 销孔；每个切件生成独立资产/revision，返回 assembly 接触图，便于分件打印。只接受有 `model.step` 的参数化 revision；mesh 会明确拒绝并提示 Blender 路径。写入资产，`confirm` 必须为 `SPLIT <asset_id>`。 |
| 多视图生成 | `generate` 的 `images=[...]` 可一次提交 2–4 个视角：`front` 必填，另加 `left` / `back` / `right`；Tripo、混元 `hunyuan` / `hunyuan_openai` 支持。提交前做同物预检（轮廓 IoU + 颜色直方图），明显不是同一物体时拒绝并给出每个 pair 的分数；`options={"verify_views": false}` 可显式跳过，但 provider 仍会计费。`capabilities` 的 provider `views` 字段列出可用视角。 |
| 多参考图追溯 | `model_write(images=[...])` 与 `blender_scene(action="build", images=[...])` 接受同一套视角名；图片只作为验收/追溯参考，不参与参数化几何生成。`model_likeness` 不传 `masks` 时会按已存视角自动推导 mask 并逐个比对。 |
| 路线/切件文档 | MANUAL 增补 `route`、多视图、`model_split`、tier 30 的用法；`print3d-design` skill 同步更新。 |

## 修复（原 0.5.4）

| 问题 | 变化 |
|---|---|
| cloud/local 生成完成后 revision 仍为 `pending`，预览、测量、导出、切片全部被 geometry 门禁拒绝 | `generate_cloud` / `generate_local` 在复制 `model.stl` 后写入 `status="built"`；`add_revision` 对 cloud/local 的 built revision 校验文件存在、大小 >84 字节，并在复制后比对 manifest SHA-256 |
| 生成目录已创建、reference/spec/mask 校验或 manifest 写入失败时留下 `v001`，重试直接 `FileExistsError` | 创建目录前预检 reference/mask/spec；失败时清理本次新建目录，但 manifest 已提交的 revision 不删除；`next_revision` 跳过已占用的 revision 目录 |
| 旧的 cloud/local `pending` 记录在升级后仍不可用 | 服务器启动时执行 `recover_generated_revisions()`；只迁移 cloud/local，校验 `model.stl` 的大小和 manifest SHA-256，幂等；缺文件、空文件、校验不符会进入 `skipped` 并给出原因 |
| CLI `print3d serve` 没有启用启动恢复 | `cmd_serve` 传入 `recover_jobs=True`，与 `server.py` 的路径一致 |
| `asset_list` 把 pending 算作 built，孤儿 revision 不可见 | `built` 只统计 `None` / `built`；新增 `orphaned_revisions` 列表 |

## 兼容性

- 工具面：`core` 12 / `standard` 28 / `all` 30；新增 `route` 和 `model_split`，其余工具名和 schema 不变。
- `generate` 的 `images` 与 `prompt` / `image` 互斥；多视图至少 2 张、最多 4 张，`front` 必填。
- `model_split` 只支持 build123d 且有 `model.step` 的 revision；每次调用会创建新资产。失败时已创建的前序切件会保留，便于诊断。
- `add_revision(status="built")` 对 `kind="cloud"` / `kind="local"` 现在要求提供 `model.stl`；缺少、不可读或过小会返回 `invalid_argument`，不再创建 built revision。
- `asset_list` 的 `built` 计数语义变化：pending 不再计入；新增 `orphaned_revisions` 字段。
- recovery 只检查“文件存在 + 大小 + manifest 校验和”，不解析网格，也不证明水密性或可打印性。
- `route` 只读；`model_split` 写入资产且必须显式确认。

## 验证

- `ruff check`：通过。
- `python -m compileall -q src tests`：通过。
- `print3d tools --check`：通过，30 个工具无漂移；MANUAL 已验证。
- macOS 全量 pytest：**777 passed / 12 skipped / 0 failed**（168.75s）；`tests/test_assets.py` 25 passed。
- Windows 回归：**775 passed / 14 skipped / 0 failed**（普通 335.79s，Blender 闸门 307.81s；Windows 10.0.26300 x64、Python 3.11.18、Blender 5.3.0）。
- Windows 重点用例：`routing+split` 37 passed、`cloud_multiview` 17 passed、`assets` 25 passed；benchmark 20/20 构建成功，16 pass / 4 warn / 0 fail。
- Windows 回归结论：无阻塞问题，建议发版；打印机/AMS、Bambu LAN MQTT、云端付费生成与代码签名未在本轮覆盖。

## 资产

Windows 回归包：`windows环境/regression-0.6.0/`（wheel、sdist、测试源码、`BUILD-INFO.json`、`SHA256SUMS.txt`、回归步骤）。
