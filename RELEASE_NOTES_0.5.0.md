# Print3D 0.5.0（已发布）

0.5.0 收口 0.4.x 起排队的质量项，不改变工具面数量（core 12 / standard 26 / all 28）。

## 发布状态（2026-12-07）

- PyPI：`print3d==0.5.0`（wheel sha256 `660ff088…`，sdist `8e69ea3d…`）
- GitHub Release：https://github.com/ThinkArtWork/Print3D/releases/tag/v0.5.0
- npm：`print3d-mcp@0.5.0` 已发布（npx 启动器；DSH bundle 形态见 0.5.1）
- Windows x64 回归：**512 passed / 13 skipped / 0 failed**（525 收集）

## Breaking changes

- 0.4.0 之前的 19 个旧工具名在 0.5.0 **永久移除**：不注册、不列出、调用即 unknown tool；**没有** `PRINT3D_LEGACY_TOOLS` 兼容开关。迁移见 `docs/MANUAL.md` 的工具表与分组工具。

## 稳定性与安全

- **配置跨进程锁**：`config.json` 的读取-合并-写入持有 `config.json.lock`（POSIX `flock`、Windows `msvcrt.locking`），两个 MCP 进程或 CLI 同时保存打印机不再互相覆盖。
- **send 二次门禁**：即使切片时用了 `allow_open=True`，发送前也会重新检查源网格；未闭合/空的网格一律拒绝上传。
- **bridge token 目录 0700**：`~/.print3d/` 在 POSIX 上创建时即为 owner-only，token 文件仍 0600。
- 0.4.3 的失败 revision、ready 白名单、禁止跨源重定向、负数参数、`printer_save` merge、`is_valid` 证据继续生效。

## 工具面与兼容

- 默认只暴露 28 个工具；旧名已移除（见 Breaking changes），不存在兼容开关。
- 工具分层保持 core 12 / standard 26 / all 28。

## 测试

- 新增核心旅程测试（write → build → validate → printability → preview → report）、配置并发写测试、默认工具面测试、send 开网格拒绝测试。
- 全量测试与 `ruff check src tests benchmark` 通过（数字见回归报告）。

## 已知边界

- 打印机/AMS、真实打印仍需硬件；Blender 渲染需要 4.2+。
- printers 适配器的进一步拆分留待 0.6；工具层错误信封已统一，各工具内部仍保留冗余的 `except Print3DError` 分支。
