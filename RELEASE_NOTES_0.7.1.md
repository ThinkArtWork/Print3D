# Print3D 0.7.1

> 0.7.1 性能与审计修复版。建模、测量与切片的重复调用从秒级降到毫秒级，静态上下文与单次会话 Token 明显下降；同时修复外部审计发现的一批缓存、切片与下载校验问题。工具名、已有参数与 `confirm` 字符串不变。

## 性能

| 场景（macOS 本机基准） | 0.7.0 | 0.7.1 |
|---|---|---|
| `model_build` 预热后稳态 | ≈2.1 s | ≈0.08 s（约 27×） |
| 重复 `model_measure` | ≈1.1 s | ≈0.002 s |
| `slice(action="plan")` 重复 | ≈0.19 s | ≈0.002 s |
| 相同切片请求第二次（缓存命中） | ≈0.39 s | ≈0.05 s（`reused: true`） |
| 切片器探测（`--help`） | ≈0.085 s | ≈0.0002 s |

- 新增热解释器池：CAD / 特征 / 可打印性 / 配合 / 工程图子进程在 POSIX 上用常驻 zygote fork，省去每次约 1.9 s 的 Python + build123d 导入；Windows 自动回退冷启动，`PRINT3D_NO_WARM_POOL=1` 可禁用。
- 新增按内容寻址的缓存（`<workspace>/cache/`）：构建产物、特征测量、测量报告、可打印性、打印门禁、切片器探测与切片结果；键包含脚本 / STL / STEP / 预设 / 代码版本等指纹，删除 `cache/` 即强制重算。
- 端到端实测（真实 BambuStudio，A1 profile）：冷切 0.25 s / 50 层；相同请求命中缓存 0.004 s，G-code 字节一致；改层高正确 miss（0.35 s / 36 层）。
- 冷启动不变：每台机器第一次调用仍需启动解释器并导入 build123d（约 1.9 s），缓存为空时的时间与 0.7.0 一致。

## Token

- 工具 JSON Schema 合计 30,138 → 21,473 字符（描述 12,049 → 5,972）。
- MCP instructions 3,789 → 2,245；技能文档 18,372 → 12,433。
- 静态上下文合计 52,299 → 36,151 字符（−30.9%）；单次会话采样 73,630 → 56,079（−23.8%）。
- 主要来自响应去重：`model_show` 参数去冗余、`model_build` / `capabilities` / `model_measure` 精简；事实数据本身保留（孔位、壁厚、几何检查均在）。

## 修复（外部审计报告）

- **缓存身份**：`model_measure` 缓存键纳入 STL + STEP 指纹与代码版本，同一 STL 换 STEP 不再错配（Q-01）；缓存 schema 升级，旧条目不再命中，升级后第一次调用重新计算。
- **不缓存降级结果**：STEP 特征探测失败、走 STL 降级时不缓存 holes/gaps（Q-05）；缓存写失败不再让工具报错（Q-06）。
- **缓存维护**：features / measure / printability / printgate 缓存纳入 256 MB / 6 小时清理（Q-10）。
- **指纹覆盖**：features 指纹纳入 printability / preview / mesh 依赖与第三方版本（Q-11）。
- **内容键**：`content_key` 改为长度前缀拼接，避免分隔符歧义（Q-12）。
- **版本选择**：`model_drawing` / `model_view` 默认取最近“可用”（已构建）revision，不再落到未构建的 revision（Q-04）。
- **切片输入复核**：切片开始前重算 STL 哈希并与 prepare 时比对，不一致直接拒绝（Q-07）。
- **热池韧性**：池启动 / 协议失败自动回退冷路径（Q-08）；超时 / 取消 kill 整个子进程组（Q-09）。
- **退出码统一**：超时 / 取消的 `Bounded.exit_code` 统一为 `None`（Q-13；此前冷路径报 -9）。
- **错误结构化**：catalog 的 JSON 参数解析失败返回 `invalid_argument`（Q-14）；HTTP 打印机模板属性错误被捕获（Q-16）。
- **Blender 单图元数据**：单图构建恢复 `reference_meta = {"source_path": ...}`（Q-15）。
- **下载来源校验**：`download_model` 对初始 URL 与每次重定向都解析 DNS，拒绝解析到私网 / 回环的主机；本地 provider 可用 `providers.cloud.<id>.allow_private=true` 放行（S-01）。
- **打印机凭据**：basic auth 密码只从 `password_env` 读取，并支持可选 digest；连接测试覆盖（Q-03；真机未验证）。

## 行为变化

- 升级后第一次构建 / 测量 / 切片是冷启动（缓存为空）；之后重复调用命中缓存。
- `download_model` 默认拒绝私网 / 回环地址（S-01）；本地 provider 需显式 `allow_private`。
- 超时 / 取消的退出码由 -9 变为 `None`（Q-13）；依赖具体 `-9` 的脚本需要调整。
- 切片命中缓存时，结果 metadata 出现 `reused: true` / `cache: "hit"`（增量字段）。
- 新增 `<workspace>/cache/` 目录，可安全删除以强制重算；缓存不进入资产与 `print3d://assets`。

## 兼容性

- 工具名、已有参数与 `confirm` 字符串不变；新增字段均为增量。
- 记录格式向后兼容；旧缓存条目因 schema 升级自然失效。
- macOS / Linux / Windows 均支持；热解释器池仅在 POSIX 启用，Windows 自动回退（行为等价，速度提升不含 Windows 冷/热池部分）。

## 验证

- `ruff check src tests`、`ruff format --check src tests`：通过。
- `print3d tools --check`：通过（30 个工具，core 12 / standard 28 / all 30）。
- macOS 全量 pytest（`PRINT3D_REQUIRE_BLENDER=1`）：**891 passed / 12 skipped / 0 failed**（237.05 s），Blender 真机构建与渲染用例全部执行。
- 真实 BambuStudio 端到端切片（见“性能”）：冷切、缓存命中、参数变更失效三种路径均验证。
- Windows 10.0.26300 x64（Python 3.11.18，Blender 5.3.0）全量 pytest：**859 passed / 44 skipped / 0 failed**（340.03 s）；带 `PRINT3D_REQUIRE_BLENDER=1` 同结果（339.50 s），Blender 构建与渲染用例全部执行；`ruff check` / `ruff format --check` 通过；`tools --tier` 为 12 / 28 / 30、`tools --check` 无漂移；Blender benchmark 20/20 watertight。热池在 Windows 按设计自动禁用，CAD 构建用例全部通过（功能等价，不含热池加速）。
- Windows 首轮全量发现测试侧一处跨平台缺陷：`tests/test_warm_pool.py` 的 `warm_env` fixture 未按平台 skip，热池禁用平台产生 7 个 setup error；已在测试源码修复（测试不在发布树内，不影响 wheel）。修复后两轮全量均 0 failed。
- 本版未覆盖：真实打印机 basic-auth / AMS、Bambu LAN MQTT、云端生成、GUI attach、代码签名；Windows 未安装真实 slicer，切片缓存的真实切片路径未在 Windows 复跑（单元层通过，macOS 真实 BambuStudio 已验证）；真实 Orca 端到端受本机 Snapmaker Orca 无头 segfault 阻塞（见 MANUAL §8.5 环境限制）。
