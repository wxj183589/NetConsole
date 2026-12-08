# 正式数据根 Electron 验收

## 2026-12-09 最终读回

正式注册已从两站增至九站，七个新增局点均已实际撤回、恢复原注册表摘要并重新启用。安装版已在正式根逐站切换、读回设备并恢复原活动站杭州 9。宁波 12 两份空 diff 已纳入正式清单，68 份历史附件仍缺依据。九局点总体验收 PARTIAL，未完成的现场采集与历史身份映射详见逐站报告。运行证据为 Workspace `test-data/NetConsole/_runs/domain-recovery-1524/` 下的 `formal-installed-five-sites.json`、`formal-installed-three-ningbo-sites.json` 和 `formal-installed-ningbo12.json`。以下各阶段记录按当时的核验范围保留。

2026-12-09，基线提交 `b60860e2`。正式数据根 Electron 双分辨率验收 **BLOCKED**。本轮执行启动链路静态检查及历史证据核对。正式实例、两档窗口和安装态场景均未运行。

## 启动链路复核

| 入口 | 复核结果 |
| --- | --- |
| 源码 Electron | `--real-dev-data` 使用开发数据定位逻辑，显式拒绝 `D:\NetConsoleData` 及其子目录。源码路由验收脚本另要求隔离根与 Backend health 的根路径相同。 |
| 业务回放 | `NETCONSOLE_SITE_DATA_MODE=read_only` 的后端条件仅影响既有 Ground 仓储，并要求禁用采集且数据库文件存在。启动组合根仍会创建其他服务并运行恢复流程。 |
| 正式 Backend | `create_app` 启动调用 `recover_incomplete_upgrades`。活动局点调用 `Database.initialize(startup_policy="production_safe")`，此流程使用普通 SQLite 连接并允许受限身份 Schema 迁移。随后发起孤儿采集记录恢复，满足条件时更新 `collect_runs`，还会执行 AP Identity 索引 `ensure_index`。生命周期内另有站点包暂存恢复。 |
| 打包验收 | `pnpm run smoke:package` 打包后调用 `package-smoke.mjs`。其中的 AP Identity 启动 smoke 先建立隔离 fixture，设置 `NETCONSOLE_RUNTIME_MODE=test` 和 `NETCONSOLE_STORAGE_MODE=isolated_test`，再拉起解包制品。 |

启动写入与恢复路径足以阻止对正式数据根做端到端只读验收。数据根只读保障须覆盖 Backend 初始化、恢复、SQLite 打开模式与后台服务，并验证窗口指向该运行实例。

源码位置见 [源码 Electron 启动](../../apps/desktop_electron/scripts/dev.mjs)、[Backend 生命周期](../../src/netconsole/backend/api/main.py)、[SQLite 启动策略](../../src/netconsole/core/database.py)、[孤儿采集恢复](../../src/netconsole/repositories/device_fact_repository.py)、[源码路由验收](../../apps/desktop_renderer/tests/source-electron-route-acceptance.mjs)、[打包 smoke](../../apps/desktop_electron/scripts/package-smoke.mjs)。

## 历史证据核对

| 分辨率 | 当前正式数据根 | 2026-12-08 源码 Electron 隔离候选 |
| --- | --- | --- |
| 1920×1080 | BLOCKED | 记录含 7 个场景，覆盖设备档案与筛选、无线管理与 AC 筛选、组织结构与筛选、AP 布点设计。 |
| 2560×1440 | BLOCKED | 记录含同样 7 个场景。 |

历史索引位于 Workspace 的 `test-data/NetConsole/domain-evidence-01a2524b/native-1920.json` 与 `native-2560.json`。本轮确认索引引用的 14 个截图文件均存在。两组索引首项分别记录原生窗口 1920×1080、2560×1440 和内容区 1904×1072、2544×1432。历史范围和场景见 [无线管理与设计验收](./WIRELESS_1_5_24_ELECTRON_HCL_ACCEPTANCE.md) 与 [领域拆分验收](./DOMAIN_REFACTOR_ACCEPTANCE.md)。

## 只读替代路径

| 路径 | 本机证据 |
| --- | --- |
| 现有 VSS 快照 | `vssadmin list shadows /for=D:` 返回需要提升管理员权限，`Win32_ShadowCopy` 的 CIM 查询初始化失败。现有快照可用性未能确认。即使能读取快照，现有启动链仍需可写的业务数据库。 |
| 写时复制 | `Get-Volume -DriveLetter D` 确认 D 盘为 NTFS。当前项目和主机未找到已配置的写时复制候选入口。当前剩余约 71.2 GB，占卷容量约 10.7%。 |
| 受限进程与隔离输出 | `NETCONSOLE_RUNTIME_ROOT` 可隔离运行目录和日志。正式局点数据库和配置文件仍由 `data_root` 解析。项目内未找到为 Backend 和 Electron 子进程提供已验证只读令牌的入口。仅拒绝写入还可能让必经的初始化或恢复失败。 |

本轮保持正式启动和小型正式 UI 验收为 `NOT RUN`。

`PRODUCTION_DATA_MODIFIED=0`

`DATABASES_REMOVED=0`
