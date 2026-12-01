# RC-1.2 功能缺口矩阵

盘点基线为产品 `8506b8da` 和 DevStatus `6999ef6`，两者均与远端一致。下表根据 RC-1.1 的验收矩阵、Renderer 路由与对应业务入口整理。历史证据以 RC-1.1 为准，RC-1.2 的源码 Electron 场景逐项复测。

| 优先级 | 模块 | 状态 | 已核对的入口与待验证项 |
| --- | --- | --- | --- |
| P1 | 首页工作台 | PARTIAL | `DashboardView` 有设备状态、任务、日志和常用操作。首次可见时间、失败恢复与跨局点切换待测。 |
| P1 | 设备管理与设备档案 | PARTIAL | `DeviceManagementView`、`DeviceArchiveListView`、`DeviceDetailView` 独立挂载，详情以设备标识路由。此前已验证台账和批量操作。档案组内搜索、首次加载、页码恢复与技术页签待复验。 |
| P1 | 控制台 | PARTIAL | `ConsoleWorkspaceView`、`TerminalPasteDialog` 与独立窗口入口存在。RC-1.1 有回环双协议证据；本轮补预览期间切换目标、取消、重连和多窗口资源释放。 |
| P1 | 无线管理 | PARTIAL | `AcControllersView` 与 `AcManagementView`，历史证据含单 AP 组名正式采集。双 AP 隔离、光衰阈值与历史语义待复验。 |
| P1 | 轨道交通 | PARTIAL | 组织、基础资料、轨旁 AP、无线看板各自路由。工程关联写入归属、轨旁快照与导出一致性、原位重试待复验。 |
| P2 | Ground | PARTIAL | `GroundUnattendedView` 和 `GroundUnattendedReplayView` 分开。短时实际操作及切换实时、归档的隔离性待复验。 |
| P1 | MR 与 MESH | PARTIAL | 实时与回放分开挂载。MESH 已有百万行历史绘图和单次宽窗口证据，当前缺少三档同源性能对照、双模式导出和缩放验收。 |
| P1 | 任务中心 | PARTIAL | `JobCenterView` 按任务类型挂载。五类采集有 RC-1.1 追溯证据，需复验局点过滤、内部任务过滤与失败重试。 |
| P1 | 通用配置下发与回读回滚 | NOT IMPLEMENTED | 现有待审阅配置生成是任务入口，通用执行与回滚待实现。实际设备写入按授权范围执行。 |
| P2 | 工具集与网络服务 | PARTIAL | `NetworkToolsView` 与网络组件、无线扫描、本机监听独立。Ping、Traceroute 状态、时间轴及原生保存待复验。 |
| P2 | 文件管理 | PARTIAL | `FileManagerWorkspaceView` 与 `DeviceFileTransferView` 分开，带设备 UUID 的旧本地入口转入 SFTP。预览、校验、设备传输与归档待复验。 |
| P1 | 系统设置 | PARTIAL | `SystemSettingsView` 已有定时重启设置。本轮移植系统级光衰阈值，源码 Electron 验证默认、保存、重新打开及恢复默认。重启后回读和轨旁使用新阈值的操作级证据待补。 |
| P2 | 软件说明与维护 | PARTIAL | `SystemMaintenanceView` 承载运行日志、命令参考及维护。失败重试、筛选和版本证据待复验。 |
| P1 | 跨模块导航 | PARTIAL | 路由组件已经动态导入。`workspace.activateTab` 捕获导航异常后恢复原页，调用方无法区分失败与成功。需要重现故障并验证原位重试和并发导航。 |

初始审计未确认 P0 数据破坏或跨局点串写。各模块的空操作、旧请求覆盖、重复提交和错误归因仍需用对应业务场景核实。

[RC-1.1 验收矩阵](RC1_ACCEPTANCE_MATRIX.md) · [RC-1.1 阶段报告](RC1_FINAL_REPORT.md)
