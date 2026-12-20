# Print3D 0.8.0

> 2026-12-21 发布。建模引擎扩展版：把只内置 build123d 的建模入口改造成引擎适配层，新增 Sculta（原 Forma）与 FreeCAD 无头引擎，并开放 `cad.engines` 配置声明的第三方子进程引擎。默认行为不变：`model_write` 不传 `engine` 仍是 build123d。

## 多建模引擎

- **`engine=` 选择引擎**：`model_write(script, engine="build123d")` 默认仍是 build123d（老脚本零修改）。引擎名写入版本的 `kind` 字段，`model_write` / `model_build` / `model_show` 的 revision 行带 `engine`；之后的 `model_write(asset_id=...)` / `model_build` 自动沿用版本引擎。一个资产只属于一个引擎，跨引擎写版本会被拒绝并提示新建资产；未知引擎返回 `adapter_unknown`，`details.available` 列出可选引擎。
- **Sculta（原 Forma）**：外部无头多面体引擎（`npm install -g sculta-3d` 或 `cad.sculta_path`）。源码以毫米为单位、每个版本一个 part，输出 STL 与 STEP；`parametric=false`、不能导入 STEP（传 `input=` 会被 `invalid_argument` 拒绝）。
- **FreeCAD 无头引擎**：用 `freecadcmd` 执行使用 FreeCAD 模块（如 `Part`）的脚本，定义 `build_part()` 返回 Part 形状（也可返回形状列表），输出 `model.stl` / `model.step`；支持 STEP 输入（`Part.read(INPUT_STEP)`）。脚本通过静态检查：允许 `FreeCAD`、`Part`、`Sketcher`、`Draft`、`Mesh`、`MeshPart`、`Import`、`ImportGui`、`PartDesign`、`BOPTools`、`math`；`build_part()` 必需。`Vector` 在 `FreeCAD` 模块（`import FreeCAD as App; App.Vector(...)`）。安装 FreeCAD 后可用 `cad.freecad_path` 指定 `freecadcmd`，或让它在 PATH 中（macOS 自动找 `/Applications/FreeCAD.app`）。
- **`cad.engines` 第三方引擎**：在 `config.json` 声明 `{"command": [...], "parametric": true, "step_input": false}`，即可用 `engine="mycad"` 调用任何语言写的桥。协议 `print3d-engine/1`：Print3D 通过 `<command...> <request.json>` 子进程 + stdout JSON 通信；`probe` / `check` / `build` 三个 action；`build` 负责写 `<workdir>/model.stl`（可选 `model.step`）。`check` / `probe` 各 15 秒超时，源码 64KB 上限统一把关；命令不经过 shell。
- **能力发现**：`capabilities.engines` 列出全部已注册引擎（默认引擎在前，含 `name`、`available`、`default`、`parametric`、`outputs`，可用时带 `version`；不可用时带 `reason` / `hint`）。`route` 的 `availability` 新增 `engines` 数组。
- **查看、安装和升级**：新增 CLI `print3d engines`（状态：版本、可执行文件、安装命令）、`print3d engines install build123d`（pip 或 uv 安装 `build123d>=0.9,<0.15`）、`print3d engines install sculta`（`npm install --global sculta-3d`）。`print3d engines install freecad` 不自动安装，返回带下载地址的 `invalid_argument`。`print3d doctor` 为非默认引擎追加 `engine:<name>` 检查（缺失为 warn、不影响 ok）；启动时若所有引擎都不可用，`print3d serve` 向 stderr 打印一行提示。**安装命令只在显式运行 CLI 时执行，`serve` 和任何 MCP 工具都不会自动安装软件。**
- **配置**：新增 `cad.sculta_path`、`cad.freecad_path`、`cad.engines`。
- 手册中英文新增 5.7（建模引擎）、5.8（`cad.engines` 协议）、5.9（查看/安装/升级引擎）。

## 兼容性与 Windows 回归修复

- 默认 build123d 路径、既有 30 个 MCP 工具与 tier 分布不变；没有新增 MCP 工具。
- 新增参数/字段均为增量：`model_write.engine`、`capabilities.engines[].version` / `engine` revision 字段、`route.availability.engines`。
- 旧资产（`build123d` / `blender` / `cloud` / `local`）语义不变；engine 名称即原来的 `kind`。
- 引擎是可选依赖：未安装时以 `available:false` 出现在 `capabilities.engines`；`model_build` 用不可用引擎会失败并带安装提示。
- **build123d 依赖上限 `<0.15`**：build123d 0.15.0 改用 nanocct、不再提供 OCP，而几何特征相关 worker 仍依赖 OCP，全新安装 0.15.0 会导致 5 个测试失败。`print3d[cad]` 的依赖约束与 `print3d engines install build123d` 统一为 `build123d>=0.9,<0.15`；已装 0.15.x 的环境可运行 `print3d engines install build123d` 重装到 0.14.x。
- **Windows 并发锁竞态**：`filelock.acquire` 不再向零字节锁文件先写 `\0` 再 `msvcrt.locking`（改为直接锁定 EOF 之外的 1 字节，避免与已持锁进程冲突）；`JobStore` 的加载路径对另一进程 `os.replace` 瞬间导致的 `PermissionError` 做 6 次短重试（20→100 ms 退避）。新增 3 个对应测试。
- **格式**：对 6 个文件执行 `ruff format`（纯格式变更），Windows 验证机上的 `ruff format --check src tests` 通过。

## 验证

- `ruff check src tests`、`ruff format --check src tests`：通过。
- `print3d tools --check`：通过（30 个工具无漂移）。
- macOS 全量 pytest（`PRINT3D_REQUIRE_BLENDER=1`，build123d 0.14.0）：**988 passed / 12 skipped / 0 failed（195.92 s）**；build123d 0.13.0 路径同样通过。
- 本机真机验证：build123d、Sculta 0.4.7、FreeCAD 26.3.0 三引擎 `model_write → model_build → model_validate → model_measure → slice` 全链路通过（macOS arm64）。
- Windows 10 Pro 26H2 Build 26300.10253 x64（Python 3.13.18，Blender 5.3.0，build123d 0.14.0 / OCP 8.0.1.1.0）：
  - 普通全量 pytest：**952 passed / 48 skipped / 0 failed**（371.67 s）；
  - `PRINT3D_REQUIRE_BLENDER=1` 全量 pytest：**952 passed / 48 skipped / 0 failed**（367.02 s）；
  - `test_concurrent_artifact_appends_do_not_lose_updates` 重复 20 次：**20 passed / 0 failed**；
  - `ruff check` / `ruff format --check` / `print3d tools --check` 通过，doctor 6 pass / 5 warn / 0 fail，手工检查 38 个断言全过；
  - Windows 比 macOS 多 1 个按设计 skip 的用例（`test_windows_lock_does_not_write_before_locking` 在 Windows 上跳过 POSIX 模拟分支），两边总用例数一致（1000）。
- Windows 回归经过三轮：首轮暴露 build123d 0.15.0 兼容性与格式检查问题；第二轮暴露 Windows 并发锁竞态；第三轮以上修复全部通过。Sculta 与 FreeCAD 在 Windows 验证机上未安装，未做真机验证（按报告属于范围外）。
- 新增测试：`tests/test_engines.py`、`tests/test_sculta_engine.py`、`tests/test_freecad_engine.py`、`tests/test_engine_plugins.py`、`tests/test_engine_setup.py`；`tests/test_routing_readiness.py` / `tests/test_capabilities.py` / `tests/test_model_tools.py` 相应更新。

## 安装

```bash
uvx --python 3.11 --from "print3d[cad]==0.8.0" print3d init
```

只做切片/打印时用 `print3d==0.8.0`（不含 CAD 依赖）。npm 启动器：`npx -y print3d-mcp@0.8.0`。引擎状态与显式安装：`print3d engines`、`print3d engines install build123d`、`print3d engines install sculta`；FreeCAD 请在系统自行安装（`print3d engines install freecad` 会给出下载地址）。
