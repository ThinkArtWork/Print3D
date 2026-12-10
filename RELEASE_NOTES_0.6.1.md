# Print3D 0.6.1

> 0.6.1 修复版。修复 `route` 分支优先级、通用 HTTP `header` 认证、`send` 源网格复检、job 记录并发写、G-code 裁剪原子替换和资产 manifest 锁文件名；统一图片输入校验并完成代码格式化。工具面仍为 30 个，MCP schema 不变。

## 修复

| 问题 | 变化 |
|---|---|
| `route` 在 `decomposable=False` 时先命中 likeness/organic 分支，`dimensions` 与 `both` 分支不可达，推荐出无法保证尺寸的 cloud 路线 | 调整分支顺序：`dimensions` / `both` 优先；`decomposable=False` 只影响未声明验收或 likeness 的路线。`acceptance=dimensions, decomposable=False` 现在返回 parametric/medium，理由不再出现“nothing needs to fit or measure”。 |
| 通用 HTTP 打印机接受 `auth.type=header`，但 status/start/cancel/upload 从未发送该 header；三套模板规则不一致 | 新增统一的 header 渲染与校验；`header` 认证真正接线到所有 HTTP 操作。支持 `{"type":"header","name":"Authorization","value":"Bearer {api_key}"}`，也兼容旧的 `{"type":"header","header":"..."}`；拒绝 CR/LF、非法 header 名和非字符串模板。 |
| `send` 在切片记录缺少源 STL 时静默跳过打印性复检，`allow_open=True` 切出的开放网格可能被送到打印机 | 切片记录写入 `source.stl_sha256`、`allow_open`、`watertight`、`checked_at`；`send` 重新校验源 STL 存在、SHA-256 一致，并执行 `_require_printable(allow_open=False)`。旧记录没有 source 证据时 fail closed，提示重新切片。 |
| `job.json` 的 transition / set_progress / add_artifact 是无锁读—改—写，并发时可能丢 artifact、覆盖终态 | 三个写操作统一走 `_mutate()`：锁内重读、修改、原子保存；保持原有错误优先级和 `0600` 权限。新增多进程/竞争测试。 |
| G-code 工具宏裁剪直接重写原文件，崩溃可能留下半截文件，且 `write_bytes` 可能改变权限 | 改为同目录临时文件 + `os.replace`；先只读扫描，无删除时不触碰原文件；保留原文件权限；失败清理临时文件。 |
| 资产 manifest 锁实际生成 `manifest.json.lock.lock`，与 `filelock` 的 `.lock` 约定不一致 | `_serialised` 直接把 `manifest.json` 传给 `exclusive()`，锁文件恢复为 `manifest.json.lock`。 |
| 图片入口只做后缀/嗅探，缺少统一的字节数、像素上限和可解码校验 | 新增共享 `validate_image_file()`：存在性、后缀、12 MiB 字节上限、magic bytes、Pillow 头部解析、40 MP 像素上限；workspace 路径与外部路径分别走统一入口。 |

## 其他变化

- 新增/补齐类型注解，`ruff format` 覆盖 175 个文件；`ruff check src tests` 与 `ruff format --check src tests` 均通过。
- `route`、`slice`、`send` 的 MCP schema 与工具名不变；工具面仍为 core 12 / standard 28 / all 30。
- 不新增运行时依赖。

## 兼容性

- **旧切片记录**：0.6.0 及更早生成的切片没有 `source` 证据，`send` 会拒绝并提示重新切片。这是有意的 fail-closed 行为。
- **通用 HTTP header 认证**：以前配置了 `auth.type=header` 但实际未发送的用户，升级后会开始发送 header；请确认 `name`/`value` 或旧 `header` 字段配置正确。
- **G-code 权限**：裁剪后保留原文件权限，不再可能变成 `0600`。
- **manifest 锁**：磁盘上旧的 `manifest.json.lock.lock` 不会被自动删除；新版本使用 `manifest.json.lock`，旧空文件不影响运行。

## 验证

- `ruff check src tests`：通过。
- `ruff format --check src tests`：通过，175 files already formatted。
- `python -m compileall -q src tests`：通过。
- `print3d tools --check`：通过，30 个工具无漂移。
- macOS 全量 pytest（Blender 闸门）：**803 passed / 12 skipped / 0 failed**（342.27s；非闸门运行 297.72s）。
- Windows 回归：**801 passed / 14 skipped / 0 failed**（普通 328.58s；Blender 闸门 301.41s；Windows 10.0.26300 x64 / Python 3.11.18 / Blender 5.3.0）。测试 wheel SHA256 `5516ec6bb87029d6946b90d4f0c10836b64d9e98786808428a128d52fe8b905e`，冻结 commit `c916cb681871a74956d479c28e4f6aeec28d3af8`；报告见 `windows环境/regression-0.6.1/REPORT.md`。

## 资产

Windows 回归包：`windows环境/regression-0.6.1/`（wheel、sdist、测试源码、`BUILD-INFO.json`、`SHA256SUMS.txt`、回归步骤）。
