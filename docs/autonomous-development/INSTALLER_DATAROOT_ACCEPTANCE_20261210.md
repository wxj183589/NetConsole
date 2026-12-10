# 正式安装包与 DataRoot 安全验收

日期：2026-12-10

任务：NetConsole 剩余未完成任务 P1——正式安装包、DataRoot、安装/升级/修复/卸载生命周期核对。

代码基线：`github/main@679c6094717cba6482c4871dcf8d54bce30134b1`

专项分支：`codex-A/installer-dataroot-20261210`

## 结论

专项状态：**PARTIAL / BLOCKED**。

当前主线的 Full Installer/DataRoot 自动化契约通过；真实安装生命周期无法在本机安全执行。本机存在 HKLM `Software\NetConsole\DataRoot` 指针 `D:\NetConsoleData-124`，同时存在长期开发 Authority `D:\NetConsoleData-dev`，没有独立 Windows 测试环境可隔离首次安装、升级、Repair 和卸载。未运行安装器，未覆盖正式实例，未修改 HKLM。

当前正式交付已明确收敛为 Full Installer + Full Portable。`Customer` 构建入口、Customer 维护密码和 `package:customer/package:all/both` 已由当前发布文档标记为退役，不在本轮恢复旧入口或把历史 Customer 记录当作当前交付目标。

## 当前版本与入口事实

- `src/netconsole/core/version.py`：`APP_VERSION = v1.5.25`。
- `apps/desktop_electron/package.json`：版本 `1.5.25`，正式 `package` 等价于 `package:full`。
- `apps/desktop_electron/scripts/build-edition-installer.mjs`：只接受 `full`。
- `scripts/build/build_edition_installers.py`：当前 edition selection/label 只登记 Full。
- `scripts/build/package_windows.ps1`：`-Edition` 只接受 `full`，清单也只验证 Full。
- `docs/release/FULL_AND_CUSTOMER_PACKAGING.md` 与 `docs/release/BUILD_AND_RELEASE.md`：当前正式输出为 Full Installer + Full Portable，Customer 入口为历史/退役状态。

## 验收矩阵

| 验收项目 | 自动化/静态证据 | 真实 Windows 状态 |
| --- | --- | --- |
| Full 首次安装 | 安装事务、版本身份、NSIS include、DataRoot 校验有回归 | `BLOCKED`，无隔离测试环境 |
| Customer 首次安装 | 当前规范明确退役，不再作为正式入口 | `OUT_OF_SCOPE` |
| 自定义安装路径 | NSIS 路径规范化和安装目录冲突边界有回归 | `BLOCKED` |
| 自定义 DataRoot | 缺失路径、中文路径、尾斜杠、非法字符和磁盘校验有回归 | `BLOCKED` |
| 非法 DataRoot 拒绝 | `NC_PATH_INVALID_CHARACTER` 等失败关闭契约有回归 | `PASS`（自动化）；真实安装未运行 |
| 已存在普通文件保留 | `prepare_installation_data_root` 有非空目录保护和文件保留回归 | `PASS`（自动化）；真实安装未运行 |
| Repair 修复 | 安装脚本包含受控 Repair/恢复和事务诊断路径 | `NOT VERIFIED` |
| 覆盖升级 | 旧程序保护、DataRoot 复用/迁移分支有静态与单元契约 | `NOT VERIFIED` |
| 卸载 | Normal/Clean uninstall 的指针与业务数据保留策略有契约 | `NOT VERIFIED` |
| 卸载后业务数据保留 | `CLEAN_UNINSTALL` 文案与指针清理边界有回归 | `PASS`（自动化）；真实卸载未运行 |
| 重装 | 事务和 DataRoot 恢复路径可审计 | `NOT VERIFIED` |
| 程序目录/数据目录分离 | Backend、Electron 和 DataRoot 路径契约有回归 | `PASS`（自动化）；真实安装未运行 |
| 安装包 SHA-256 | 发布脚本包含清单哈希核对逻辑 | `NOT RUN`，本轮未生成新安装包 |
| 数字签名 | 需要实际制品和签名证书 | `NOT VERIFIED` |
| Windows 运行兼容性 | 当前主机脚本预检和类型检查通过 | `NOT VERIFIED`，未执行安装态启动 |
| Server 环境兼容性 | 无授权 Server 测试环境 | `BLOCKED` |

## 本轮验证

Python 安装器、DataRoot、发布契约、存储契约和诊断根定向集合：

```text
.venv/Scripts/python.exe -m pytest -q \
  tests/test_data_root_configuration.py \
  tests/test_installer_build.py \
  tests/test_windows_package_script.py \
  tests/test_release_system.py \
  tests/test_release_storage_contract.py \
  tests/test_pyinstaller_artifact_inventory.py \
  tests/test_diagnostic_data_root_guard.py
```

结果：`172 passed`。

Electron DataRoot 定向测试：`20 passed`。

Electron 类型检查：`pnpm run typecheck`，`PASS`。

Full 打包预检：

```text
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build/package_windows.ps1 -Edition full -PreflightOnly -NoOpenOutput
```

结果：`PASS`；预检确认 Git HEAD、Python、Node.js、pnpm、Python 依赖和工作树状态，未安装依赖、未运行全量测试、未生成安装包。

## 独立 Windows 生命周期验收脚本

已准备 `scripts/acceptance/windows_installer_lifecycle.ps1`。脚本默认只读计划模式，不创建目录、不运行安装器、不写注册表；在独立 Windows VM 中必须显式指定全新的空 `TestRoot` 并传入 `-Execute` 才会执行。脚本会拒绝 `D:\NetConsoleData`、`D:\NetConsoleData-dev` 和当前 HKLM `DataRoot`，并记录首次安装、升级、Repair、普通卸载、重装和 sentinel 保留结果。

计划检查示例：

```powershell
pwsh -File .\scripts\acceptance\windows_installer_lifecycle.ps1 `
  -InstallerPath D:\Artifacts\NetConsole-1.5.25-x64-setup.exe `
  -TestRoot E:\NetConsole-InstallerAcceptance\run-001
```

真实 VM 执行时另加 `-Execute`，并按需提供独立的 `-UpgradeInstallerPath` / `-RepairInstallerPath`。本机未执行该脚本，状态保持 `BLOCKED`；脚本不会自动进行清洁卸载或递归删除测试根。

Workspace layout 检查结果为 `FAIL`，原因是既有 `.pytest_cache`、未登记的历史 Worktree 和既有 `temp\electron` 容器；本轮未删除、移动或扩展这些历史内容。

## 数据与注册表安全

- 只读核对 HKLM 指针；没有写入、删除或迁移 `HKLM\Software\NetConsole`。
- 未运行安装器、卸载器、Repair 或升级程序。
- 未访问或修改 `D:\NetConsoleData`；未修改 `D:\NetConsoleData-dev`；未复制完整数据根。
- 未生成新的正式发布制品，未声明 SHA-256 或数字签名通过。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
HKLM_MODIFIED=0
INSTALLER_EXECUTED=0
```

## 关闭条件

需要用户提供或明确授权独立 Windows 测试环境，并确认测试根不是当前 HKLM 指针、Production 或长期真实开发 Authority。之后按当前 `v1.5.25` Full 入口完成：首次安装、自定义路径/DataRoot、非法路径拒绝、Repair、覆盖升级、卸载后数据保留、重装、包内启动、SHA-256 和签名核验；另在受支持 Windows Server 环境复核 Server 兼容性。Customer 不应重新加入，除非用户先改变当前发布规范并明确要求恢复其完整构建/验收链。
