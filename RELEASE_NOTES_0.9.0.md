# Print3D 0.9.0

> 2026-12-22 已发布。本版修复 Windows 回归发现的锁文件创建竞态与测试假设。安全、引擎和状态完整性审查修订版。MCP 工具数量与确认串不变，但响应格式、默认值和打印机凭据/配置接口有破坏性变化，升级前请看「兼容性」。

## 安全

- **打印机凭据命名空间隔离**：凭据只从 `PRINT3D_PRINTER_<ID>_<ROLE>` 或 `secrets.json` 的 `printers.<id>.<role>` 读取，不再接受工具传入的任意环境变量名，也不再回退到云 provider 或通用的 `<ID>_API_KEY`。`printer_save` 拒绝 `api_key_env` / `access_code_env` / `password_env`；已有凭据的打印机不能经工具跨源修改 `base_url`。旧的打印机 env 字段会被忽略，迁移见手册 §10.1。
- **配置只能由操作员改**：流量校准的 `flow_calibration.enable_gcode` / `disable_gcode`、Bambu 的 `tls_ca_file` / `tls_insecure` 只能写 `config.json`；`printer_save` 传这些字段会被拒绝，并保留原操作员配置。`flow_calibration.factors_url` 必须与 `base_url` 同源。
- **Bambu LAN 默认校验证书**；自签名证书用操作员配置的 `tls_ca_file` 指向 PEM，或在完全知情时设 `tls_insecure:true` 显式关闭校验。
- **概念图/图片 URL 下载补上 SSRF 防护**：拒绝私有、回环等非公网地址；每次重定向重新校验，且不跟随到非 HTTP(S) 或私网。确实需要本地 provider 时由操作员显式配置 `allow_private`。
- **导出限制**：`asset(action="export")` 的 `out_path` 只能落在工作区的 `exports/` 内，拒绝路径穿越、越界符号链接和覆盖 `config.json` 等保留文件。
- 通用 HTTP 打印机的请求与配置端点保持同源限制。

## 引擎

- `model_write(asset_id=...)` / `model_build` 不写 `engine=` 时沿用资产已有引擎（新资产仍默认 build123d）；`model_write.engine` 参数默认值改为 `""`。
- `print3d engines install build123d` 安装到实际探测到的 `cad.python` 解释器；`capabilities.engines` 与 `route.availability` 增加 `step_input`，FreeCAD 可以单独让 STEP 路线可运行。
- 引擎协议的非零退出码/信号/空输出一律算失败，即使 stdout JSON 写着 `ok:true`；Sculta / FreeCAD / 第三方引擎都统一检查。
- 所有建模引擎在 POSIX 上都经由 `limit_exec` 应用 CPU/文件大小/句柄限额；Windows 仍如实报告只有墙钟超时和进程树终止。
- 第三方引擎的相对命令在构建切换 cwd 后仍可用；探测缓存按 TTL 过期，失败的探测不缓存。

## 完整性

- 已成功版本的 `model_build` 失败不再擦除上一个成功状态和产物；`model_preview` / `model_validate` 仍可使用最后一份成功产物。
- `input=` 先暂存，只有构建成功才原子替换；失败不会覆盖已有 `input.step`，`stored_input` 始终描述磁盘上的文件。成功构建只记录本次实际产生的产物，不残留旧 `model.step`。
- 损坏/非 UTF-8 或结构不完整的 `job.json` 会被跳过，不再让启动流程或 list/count 崩溃；成功后的终态写盘失败仍会被强制记为 failed 任务。
- **Windows 并发锁修复**：`filelock.acquire` 对 Windows 上多进程同时创建同一新锁文件的瞬态 `PermissionError` 最多重试 20 次（2 ms 线性退避），避免并发资产/任务更新偶发失败。

## 更快、更省上下文

- `server.payload_mode` 默认改为 `"compact"`；工具结果不再返回与文本 JSON 重复的 `structuredContent`，宿主可解析文本块的 JSON。手写 `CallToolResult` 同样会压成纯文本（图片仍保留）。
- `model_measure` 共享壁厚结果，不再重复计算；特征测量走暖池并保持冷路径回退；`printability_check` 与打印闸门共享缓存；查看器 HTML 在输入不变时复用。定向测试/基准见 `tests/test_measurement.py`、`tests/test_features_cache.py`、`tests/test_printability_tools.py`、`tests/test_viewer.py`、`tests/test_response_modes.py`。

## 兼容性

- 没有新增 MCP 工具，tier 分布保持 **12 / 28 / 30**，工具名与确认串不变。
- **破坏性**：工具结果不再有 `structuredContent`；`server.payload_mode` 默认 `compact`；`model_write.engine` 默认值改为 `""`；打印机 `api_key_env` / `access_code_env` / `password_env` 字段被忽略；打印机凭据只认新命名空间；流量校准 G-code 与 Bambu TLS 只能通过 `config.json` 配置。
- `capabilities.engines[]` 与 `route.availability` 新增 `step_input` 字段；新配置字段包括 `printers[].tls_ca_file` / `tls_insecure`、相关 `allow_private` 和 `server.payload_mode` 的取值调整。
- 详见中英手册 §5.7–5.9、§9、§10、§11。

## 验证

- macOS 全量 `PRINT3D_REQUIRE_BLENDER=1 pytest -q`（build123d 0.14.0 / OCP 8.0.1.1.0、Blender 5.3.0）：**1102 passed / 12 skipped / 0 failed（212.47 s）**；并发作业用例重复 20 次 20/20。
- `ruff check src tests`、`ruff format --check src tests`、`print3d tools --check`：通过。
- Windows 11 x64（10.0.26300，Python 3.13.18，build123d 0.14.0 / OCP 8.0.1.1.0、Blender 5.3.0）全量 `pytest -q` 与 `PRINT3D_REQUIRE_BLENDER=1 pytest -q`：**1061 passed / 53 skipped / 0 failed**（609.96 s / 572.95 s）；并发作业用例 20/20，并发资产版本用例额外 10/10，锁文件压力探针 320 次 0 错误。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==0.9.0" print3d init
```

只做切片/打印时用 `print3d==0.9.0`（不含 CAD 依赖）。npm 启动器：`npx -y print3d-mcp@0.9.0`。
