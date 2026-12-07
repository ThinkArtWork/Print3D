# Print3D 0.5.2

> 本地构建，待 Windows 回归。0.5.2 把 PyPI、GitHub、npm 与仓库统一到同一个版本号；0.5.0 的已发布产物保持不变。

## 修复

| 问题 | 变化 |
|---|---|
| 并发更新同一台打印机时，后写的字段覆盖先写的字段 | `printer_save` 的 merge 改为在 `config.json` 锁内、基于磁盘上的当前条目做字段级合并；调用方快照只用来校验和补默认值，不再整条回写 |
| Windows 锁冲突直接抛错 | `filelock` 把 `ERROR_LOCK_VIOLATION`（winerror 33）与 `EDEADLK` 视为“已被占用”；CLI/服务器在另一个进程持锁时不再崩溃 |
| 失败重建仍可导出上一版 STL | `fail_revision` 清空该 revision 的 `artifacts` 映射（文件保留用于诊断）；`asset_export` 拒绝显式指定的失败 revision |
| 刚提交的任务可能被启动恢复误杀 | `JobStore.create_leased` 先取执行租约、再写 `job.json`；`interrupt_stale` 看不到未落盘的任务 |
| 只读 CLI 也会改写遗留任务 | `Runtime.create(recover_jobs=False)` 默认不恢复；只有服务器启动传 `recover_jobs=True` |

## 兼容性

- `printer_save` 的 `mode="merge"` 行为不变，但并发语义变正确；`mode="replace"` 仍整条覆盖。
- `asset_export` 对失败 revision 从“可能导出旧文件”变为明确报错；需要旧产物请导出对应可用 revision。
- `Runtime.create()` 不再自动调用 `interrupt_stale()`；依赖该副作用的调用方需显式传 `recover_jobs=True`。
- 版本号 `0.5.2`；PyPI/GitHub/npm 均未发布（发布时 npm bundle 固定 `print3d==0.5.2`）。

## 验证

- `ruff check src tests benchmark`：通过。
- 全量 pytest：见 `windows环境/regression-0.5.2/` 中的回归说明与构建时的本地结果。
- 新增回归：Windows 锁错误码识别、配置锁内合并、失败重建清空产物、失败 revision 导出拒绝、任务租赁先行、启动恢复 opt-in。

## 资产

Windows 回归包：`windows环境/regression-0.5.2/`（wheel、sdist、测试源码、SHA256SUMS、回归步骤）。
