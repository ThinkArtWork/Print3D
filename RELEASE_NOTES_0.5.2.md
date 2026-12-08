# Print3D 0.5.2

> 已发布（PyPI / GitHub / npm）并通过 Windows 回归。0.5.2 把 PyPI、GitHub、npm 与仓库统一到同一个版本号；0.5.0 的已发布产物保持不变。

## 修复

| 问题 | 变化 |
|---|---|
| 并发更新同一台打印机时，后写的字段覆盖先写的字段 | `printer_save` 的 merge 改为在 `config.json` 锁内、基于磁盘上的当前条目做字段级合并；调用方快照只用来校验和补默认值，不再整条回写 |
| Windows 锁冲突直接抛错 | `filelock` 把 `ERROR_LOCK_VIOLATION`（winerror 33）与 `EDEADLK` 视为“已被占用”；CLI/服务器在另一个进程持锁时不再崩溃 |
| 失败重建仍可导出上一版 STL | `fail_revision` 清空该 revision 的 `artifacts` 映射（文件保留用于诊断）；`asset_export` 拒绝显式指定的失败 revision |
| 刚提交的任务可能被启动恢复误杀 | `JobStore.create_leased` 先取执行租约、再写 `job.json`；`interrupt_stale` 看不到未落盘的任务 |
| 只读 CLI 也会改写遗留任务 | `Runtime.create(recover_jobs=False)` 默认不恢复；只有服务器启动传 `recover_jobs=True` |
| 切片记录无法区分请求与生效值 | `options` 固定为原始请求，新增 `effective_options` 与 `effective` 证据块；`send` 的材质校验优先用生效值 |
| `allow_open="false"` 被当成真值、`slot` 截断小数、`timeout_s` 接受负数/NaN | `slice` 控制键严格解析：布尔/整数/有限非负数，非法值在加载模型前返回 `invalid_argument`，原始 `options` 仍原样记录 |
| 失败 revision 仍可被几何工具读取 | `resolve_revision` 不再提供绕过开关；`printability_check`/`orientation_plan`/`model_measure`/`model_fit` 与预览/校验/切片一致拒绝失败 revision |
| 大模块难复用 | `printers.py`/`slicers.py`/`evaluation.py` 改为门面，实现按职责拆到 `printer_*`、`slicer_*`、`evaluation_*`；工具面、schema、描述与 annotations 不变 |
| `mesh_fit` 失败仍写成可用版本 | 失败走 `fail_revision`、不复制残留 STL；成功才 `record_build` |
| `model_manifest.json` 并发覆盖 | `AssetStore` 的写操作统一用 `manifest.lock` 串行化；`_store_files()` 统一产物/参考图复制与 hash |
| 图片嗅探整文件读入 | `images.sniff_image_file()` 只读必要字节；`models.py`/`validation.py` 共用 |
| 循环导入与重复实现 | `printer_moonraker` 延迟导入 `bambu`；`slicer_store` 用 `TYPE_CHECKING`；删除 validation 的图片嗅探副本、models 的 `_manifest_revision` 副本 |
| 巨型注册/校验函数 | `models.py`/`validation.py`/`generating.py` 的 `register` 拆为 `_register_<tool>`；`normalise_spec` 拆为 dimensions/features/visual helper。28 个工具 schema 逐字段一致 |
| 门面私有符号泄漏 | `printers.py`/`slicers.py`/`evaluation.py` 删除私有自别名；不再扩大公共面 |

## 兼容性

- `printer_save` 的 `mode="merge"` 行为不变，但并发语义变正确；`mode="replace"` 仍整条覆盖。
- `asset_export` 对失败 revision 从“可能导出旧文件”变为明确报错；需要旧产物请导出对应可用 revision。
- `Runtime.create()` 不再自动调用 `interrupt_stale()`；依赖该副作用的调用方需显式传 `recover_jobs=True`。
- `slice` 记录中 `options` 的含义恢复为“原始请求”（与 0.5.2 发布前一致）；`requested_options` 只存在于未发布的中间批次，已移除。
- 严格的 `allow_open` 拒绝 `0/1` 和字符串；依赖隐式真值的调用方需改传布尔值。
- 版本号 `0.5.2`；PyPI/GitHub/npm 均未发布（发布时 npm bundle 固定 `print3d==0.5.2`）。

## 验证

- `ruff check src tests benchmark`：通过。
- 全量 pytest：见 `windows环境/regression-0.5.2/` 中的回归说明与构建时的本地结果。
- 新增回归：Windows 锁错误码识别、配置锁内合并、失败重建清空产物、失败 revision 导出拒绝、任务租赁先行、启动恢复 opt-in、`mesh_fit` 失败不可用、manifest 并发、严格控制参数、失败 revision 统一不可读。
- 全量 pytest（冻结时）：**587 passed / 12 skipped / 0 failed**（131.79 s）；28 工具 schema 与冻结前一致。
- Windows x64：修正 2 个测试代码问题后 **586 passed / 13 skipped / 0 failed**（599 收集，220.78 s）；wheel/sdist 未改。

## 资产

Windows 回归包：`windows环境/regression-0.5.2/`（wheel、sdist、测试源码、`BUILD-INFO.json`、`SHA256SUMS.txt`、回归步骤）。
