# Print3D 0.4.3

0.4.3 是一次**稳定性与安全**修复，不改变工具清单（core 12 / standard 26 / all 28），也不引入新的依赖。

## 修复

| 问题 | 修复 |
| --- | --- |
| 失败的 `model_build` 仍被记为 `built`，预览/测量/切片默认落到没有模型的 revision | 失败写 `status="failed"`、不复制产物；`latest_revision` 跳过 failed/rolled_back；显式指定失败 revision 报 `invalid_argument` |
| `send` 只拒绝 `busy`，`unknown/offline/error/preparing` 会被当成空闲 | 显式就绪白名单：在线且 `idle/ready/standby/operational/finished`；发送前与上传前各检查一次 |
| 打印机 HTTP 客户端跟随任意重定向，API Key / `Authorization` / 自定义头可能被转发到其它源 | `follow_redirects=false`；3xx 抛 `adapter_unavailable`，提示改 `base_url` 直连 |
| `layer_height=-0.2`、`walls=-1` 等负数被静默当成“未设置” | 负数报 `invalid_argument`；`0` 仍表示未设置，`infill_density/pressure_advance/fan_speed/aux_fan_speed/fan_first_layers` 的 `-1` 是哨兵 |
| 更新 `printer_save` 时 `slots=None`、`api_key_env=""` 会清空已有配置 | 默认 `mode="merge"`：只改传入字段；`mode="replace"` 保留全量覆盖语义 |
| OCC 校验失败（`is_valid=false`）被记录但从不参与判决 | 进入 `evidence.geometry_verdict`：网格闭合但实体无效时 `warn`，`geometry.is_valid` 一并返回 |

## 验证

- macOS：全量 `pytest` **509 passed / 12 skipped / 0 failed**；`ruff check src tests benchmark` 通过。
- 新增回归用例覆盖：失败 revision 不遮蔽旧版、预览拒绝失败 revision、未知/离线打印机拒发、重定向拒发、负数切片参数、`printer_save` merge/replace、`is_valid` 降为 warn。
- Windows x64：**0 failed**；测试代码修正后 508 passed / 13 skipped（521 收集）。产品链路（CAD、Blender 构建/渲染、benchmark、GUI attach、bundle、工具分层）通过；唯一失败是测试里写死了 POSIX `/tmp`，只影响测试包，wheel/sdist 未改。

## 兼容性

- 工具名与参数结构不变；`printer_save` 的默认行为从“覆盖”改为“合并”，需要旧行为时显式传 `mode="replace"`。
- `send` 对未知状态的打印机从“放行”改为“拒绝”，依赖旧行为的上层脚本应改为先 `printer_status`。
- 切片参数负数从“忽略”改为“报错”。

## 资产

- wheel / sdist / tests-source 与 SHA256 见同目录 `SHA256SUMS.txt`；PyPI、GitHub、npm 的发布动作在 Windows 验收通过后再执行。
