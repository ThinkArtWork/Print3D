# Print3D 1.0.1

> 2026-12-30 已发布。本版修复资产平台（Asset Hub）看板缩略图不加载的问题，并在 README 顶部补充资产平台看板与主战坦克分件爆炸图。无新增工具、无 schema 或数据格式变更，也不含 Bambu Connect 交接。

## 修复

- **资产看板缩略图**：真实预览图因 `hidden`（`display: none`）与 `loading="lazy"` 同时存在而永不触发加载。现在缩略图容器保持可见、图片先透明占位，加载完成后添加 `.loaded` 淡入；无预览或加载失败时仍显示占位图形，`onerror` 回退逻辑保持不变。
- **回归用例**：`test_dashboard_thumbnails_are_not_hidden_before_lazy_load` 校验看板渲染模板中缩略图不提前 `hidden`，防止该问题回归。

## 文档与样例

- README 顶部新增资产平台只读看板截图（`docs/images/asset-hub.png`，示例库）和主战坦克分件爆炸图（`docs/images/tank-exploded.png`）；中英文 README 的图片链接与说明同步。
- 版本口径、安装命令与历史版本表更新到 1.0.1；1.0.0 的发布说明保留在 `release-notes/RELEASE_NOTES_1.0.0.md`。

## 验证

- macOS（Python 3.13.11、Blender 5.3.0，`PRINT3D_REQUIRE_BLENDER=1 .venv/bin/python -m pytest -q`）：**1261 passed / 12 skipped / 0 failed**（238.43 s，日志 `.print3d/logs/full-pytest-1.0.1.log`）。
- `ruff check src`、`print3d tools --check`（core 14 / standard 31 / all 41，0 issues）、版本一致性 2 项、资产平台定向 20 项均通过。
- 真实 Chromium（Playwright）看板验证：7 张真实预览图加载完成并淡入，1 张无预览资产保持占位图形；搜索「楼阁」、`#动物` 标签筛选与详情抽屉预览正常。
- Windows 回归未在本版重跑（见「已知问题与范围」）；本版不含 MCP 工具或产品逻辑变更。

## 已知问题与范围

- 本版是补丁版，**不含 Bambu Connect 交接**。Bambu LAN 在 Bambu Lab A1 上的已知问题与 1.0.0 相同：MQTT/TLS、状态读取、Bambu Studio 无头切片、FTPS 上传与 LAN 发送握手已验证，但 A1 固件要求第三方 LAN 打印任务经 Bambu Connect 启动（`0500-4003`），物理打印尚未完成；`cancel` / `flow_calibrate` 未做真机验证，X1 / P1 未验证。详见 [1.0.0 发布说明](RELEASE_NOTES_1.0.0.md)。
- 本版未重新执行 Windows 回归；改动的看板渲染与缩略图加载在 macOS Chromium 实测覆盖，HTML/JS 行为与平台无关。

## 兼容性

- 无新增或修改的 MCP 工具、schema 与确认串；工具面仍为 core 14 / standard 31 / all 41；`asset_*` 仍为 7 个。
- 工作区、资产 manifest 与 SQLite 索引无需迁移；升级后直接启动即可。
- Python 包、`server.json`、DSH bundle 与 npm 启动器版本保持同步；npm 启动器 `print3d-mcp@1.0.1` 固定 `print3d==1.0.1`。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==1.0.1" print3d init
```

只做切片/打印时用 `print3d==1.0.1`（不含 CAD 依赖）。npm 启动器：`npx -y print3d-mcp@1.0.1`。
