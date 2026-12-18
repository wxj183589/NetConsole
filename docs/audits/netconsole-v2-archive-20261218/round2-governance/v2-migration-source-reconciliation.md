# Round2 V2 migration source reconciliation update

Current verified source baseline: 6702ed0108ba79dd49bbdb8925a60689d0461ee2
The detailed 34-module static reconciliation is retained below as prior evidence. This update records that subsequent inheritance review must use 6702ed01; the older 6ce6b09b is not the sole audit target.

## Previous detailed reconciliation

# NetConsole V2-C 34 module source reconciliation

Source baseline: 6ce6b09b2330d43087ef57f62ac03f26a7661614

This report checks only the repository paths listed by the C migration ledger and whether cited evidence objects are reachable. Path presence is not runtime adoption, real-data validation, installation validation, or field acceptance.

Module rows: 34
PATHS_PRESENT_ONLY: 34
PATHS_MISSING_OR_UNVERIFIED: 0

| ID | Module | Decision | Path status | Evidence objects |
|---|---|---|---|---|
| M01 | 设备管理与设备档案 | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M02 | 设备采集／批量诊断 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M03 | SSH/Telnet 终端 | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M04 | 组织、线路拓扑 | REUSE / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M05 | 轨道基础资料、关系 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M06 | AP 布点与工程设计 | KEEP / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M07 | AC 管理和 FIT-AP 资源 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M08 | AC MESH Link | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M09 | 轨旁 AP 业务与光衰 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M10 | 无人值守生命周期 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M11 | Quick Ping | REUSE / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M12 | Heartbeat | REUSE / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M13 | Syslog | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M14 | 历史归档/回放 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M15 | 车载 MR 在线/离线会话 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M16 | MR 原始 MESH 日志 | REUSE / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M17 | 车辆主备映射与在线信息 | REUSE / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M18 | 通信质量模型 | REFACTOR / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M19 | 任务中心、队列与结果 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M20 | 多局点/导入导出 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M21 | 配置采集/Netconfig | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M22 | 文件管理、SFTP 与诊断导出 | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M23 | 轨旁报表、Excel/WPS | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M24 | 网络工具、计算与扫描 | KEEP / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M25 | 本机流量工具 | KEEP / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M26 | 本地网络服务 | KEEP / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M27 | 系统配置、版型与升级 | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M28 | 运行维护与诊断 | REUSE / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M29 | 库升级及回滚 | REFACTOR / P0 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M30 | 命令参考与业务日志 | KEEP / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M31 | 系统工具目录 | KEEP / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M32 | 独立旧 Syslog 工作区 | DEPRECATE / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M33 | 历史远端执行 Agent | DEPRECATE / P2 | PATHS_PRESENT_ONLY | reachable=; unreachable= |
| M34 | 完整跨源通信质量模型（V2 新目标） | REFACTOR / P1 | PATHS_PRESENT_ONLY | reachable=; unreachable= |

## Boundary

All 34 rows have a reproducible static path/object check. The result does not upgrade directory presence, reachable commits, or offline evidence into product cutover, real database validation, Windows/Electron installation validation, or field acceptance.