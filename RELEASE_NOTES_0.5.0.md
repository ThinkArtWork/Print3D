# Print3D 0.5.0（本地构建，未发布）

0.5.0 收口 0.4.x 起排队的质量项，不改变工具面数量（core 12 / standard 26 / all 28）。

## 稳定性与安全

- **配置跨进程锁**：`config.json` 的读取-合并-写入持有 `config.json.lock`（POSIX `flock`、Windows `msvcrt.locking`），两个 MCP 进程或 CLI 同时保存打印机不再互相覆盖。
- **send 二次门禁**：即使切片时用了 `allow_open=True`，发送前也会重新检查源网格；未闭合/空的网格一律拒绝上传。
- **bridge token 目录 0700**：`~/.print3d/` 在 POSIX 上创建时即为 owner-only，token 文件仍 0600。
- 0.4.3 的失败 revision、ready 白名单、禁止跨源重定向、负数参数、`printer_save` merge、`is_valid` 证据继续生效。

## 工具面与兼容

- 默认只暴露 28 个工具；0.4.0 之前的 19 个旧名默认**不注册、不可调用**（列表同样不出现）。
- 兼容开关：`PRINT3D_LEGACY_TOOLS=1` 可临时恢复旧名，用于 0.4 时代脚本迁移，计划 0.6 删除。
- 工具分层保持 core 12 / standard 26 / all 28。

## 测试

- 新增核心旅程测试（write → build → validate → printability → preview → report）、配置并发写测试、默认工具面测试、send 开网格拒绝测试。
- 全量测试与 `ruff check src tests benchmark` 通过（数字见回归报告）。

## 已知边界

- 打印机/AMS、真实打印仍需硬件；Blender 渲染需要 4.2+。
- slicers/printers 的进一步模块拆分、工具层错误装饰器尚未完成，留待 0.6；`PRINT3D_LEGACY_TOOLS` 也会在 0.6 移除。
