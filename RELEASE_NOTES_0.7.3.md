# Print3D 0.7.3

> 0.7.3 是 DSH 插件兼容性修复版，2026-12-17 发布。Python 服务代码与 0.7.2 相同；改动集中在 `print3d-mcp` DSH bundle 的版本门槛与遗留的 Python 版本锁定。

## 改动

- `print3d-mcp` 的 `engines.dsh` 改为只设下限 `>=0.3.0-rc.3`，不再设置最高版本上限；DSH 0.3.x 不再被判为不兼容。
- 修正 `cordis.patch.yml` 中 DSH 行遗留的 `print3d==0.6.1` 锁定：DSH 行与 npx 启动器改为 `print3d==0.7.2`。
- npm 的 `print3d-mcp@0.7.3` 是 DSH bundle 兼容性修复，仍锁定 `print3d==0.7.2`（Python 服务代码与 0.7.3 相同）。

## 兼容性

- 工具名、参数、`confirm` 字符串与 Python 服务行为均与 0.7.2 相同。
- DSH 插件版本要求：`engines.dsh` 为 `>=0.3.0-rc.3`（只设下限）。
- 仍需 Python 3.11+ 与 `uvx`。

## 验证

- macOS 本机：`PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q` → 951 passed, 12 skipped；`ruff check src` 与 `print3d tools --check` 通过。

## 升级

```bash
uvx --python 3.11 --from "print3d[cad]==0.7.3" print3d init
```

DSH：在插件管理器更新 `print3d-mcp`。
