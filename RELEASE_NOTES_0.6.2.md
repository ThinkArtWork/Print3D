# Print3D 0.6.2

> 0.6.2 修复版。修复 Bambu LAN 适配器在真实 Bambu Lab A1 上暴露的三个缺陷：状态被未请求的增量快照污染而永远读到 `unknown`、FTPS 上传在数据已送达后必定超时、G-code 里的固件虚拟挤出头 `T255`/`T1000` 被当成真实工具头而拒绝上传。工具面与 MCP schema 不变。

## 修复

| 问题 | 变化 |
|---|---|
| A1 在客户端订阅后会主动推送 `msg:1` 增量快照（常只含 `wifi_signal`/`bed_temper`），`_BambuMqtt.request` 把第一条带 `print` 的消息当成回复，导致 `gcode_state` 永远读不到：`printer(action="status")` 恒为 `state="unknown"`、`ready=false`，`send` 因此拒绝一切任务 | 新增 `is_answer()` 判定：只有带 `info`，或 `print` 里含 `gcode_state`/`command`/`result` 的消息才算回复；`status()` 改为发送 `pushing.pushall`（`version=1`、`push_target=1`、带 `sequence_id`）请求完整报表。 |
| Bambu 的 FTPS 不回应数据连接上的 TLS `close_notify`，`ftplib.storbinary` 在数据完整送达后仍抛 `TimeoutError: The read operation timed out`，上传 job 以 `internal_error` 失败（打印机侧文件其实已落盘） | 新增 `_ImplicitFTP_TLS.store()`：自行 `ntransfercmd` + 分块发送，数据连接以 2s 超时尝试 `unwrap`（失败即忽略）后关闭，再读 226 响应。上传不再受打印机收尾行为影响。 |
| Bambu 机型起始 G-code 用 `T255`（退料回 AMS）和 `T1000`（挤出校准）表示虚拟挤出头；`parse_gcode` 把它们计入 `toolheads`，单喷嘴 A1 的切片记录变成 `[0, 255, 1000]`，`send` 报 `G-code uses tool T1000 but printer a1 declares 1 toolhead(s)` | 新增 `_VIRTUAL_EXTRUDER_MIN = 250`：`T250` 及以上的编号视为固件虚拟挤出头，不计入工具头集合。 |

## 其他变化

- 新增 5 个回归测试：完整报表请求、增量快照不被当成回复、`is_answer` 判定矩阵、FTPS 收尾超时被容忍、Bambu 虚拟挤出头不计入工具头。
- `ruff check src tests`、`ruff format --check src tests`、`print3d tools --check` 均通过；工具名、MCP schema、工具面数量不变。

## 兼容性

- **状态口径变化**：以前把 A1（及其他在订阅后推送增量快照的机型）读成 `unknown` 的调用，现在会得到真实状态（如 `complete`/`idle`）；`send` 的 ready 闸门随之正常放行，请确认热床确实空闲后再打印。
- **工具头数量**：Bambu 切片的 `metadata.toolheads` 由 `[0, 255, 1000]` 变为 `[0]`；已有多工具头机型（0–9）不受影响。
- 打印机配置、切片预设、secrets 路径与格式均无变化，无需迁移。

## 验证

- `ruff check src tests`：通过。
- `ruff format --check src tests`：通过，175 files already formatted。
- `print3d tools --check`：通过，工具面与文档一致。
- macOS 全量 pytest：**808 passed / 12 skipped / 0 failed**（181.43s）。
- 真实硬件（Bambu Lab A1，LAN 模式，固件 01.09，BambuStudio 02.09.02.62）：`printer(action="status")` 返回 `complete/ready`；切片 100 层 / 2266s；`send(start=False)` 上传到 `/cache/*.gcode.3mf` 成功（约 5s），文件在打印机上可列。**启动打印尚未实机验证**（本轮按用户要求只上传不启动）。
