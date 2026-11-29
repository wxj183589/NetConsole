# NetConsole Phase 5.8.2 最终验收

**PARTIAL**。从 `dbb47528` 开始，在 `codex-A/phase582-business-closure` 交付已验证的修复。主线集成与正式 NSIS 制品留待布局门和发布门通过。交付提交和推送核验以本报告所在的分支 Git 历史与 DevStatus 交接记录为准。

| 范围 | 本轮实证 | 待验收 |
| --- | --- | --- |
| P0 设备档案 | AC、SW、FIT-AP 三台通过正式 API 完成配置采集、历史查询、差异和 ZIP 下载 | 桌面档案人工路径 |
| P0 任务中心 | AC 真实配置任务及结果导出，拒绝回显与重试有隔离回归 | 实机配置下发、剩余任务类型的全流程 |
| P0 无线 | AC 真实采集一台 FIT-AP，保存服务关系和 `default-group`，AP Telnet 独立复连成功 | 多组全量清单、跨 AC 迁移、重上线及重复身份现场验证 |
| P1 轨旁 AP | 稳定光衰历史顺序，已有自动归属与历史回归通过，SW 返回 LLDP 邻居 | 真实轨旁归属及实际光值异常和恢复 |
| P1 控制台 | 任务及串口取消边界回归 | 实机多窗口、长会话与回放人工验收 |
| P1 Ground | 两线真实样本分页、跨局点隔离，Syslog 和 Heartbeat 导出核验 | 所有 MR、完整筛选及 Windows 原生另存 |
| P1 SFTP | AC、SW 真实上传、下载、改名及清理，断点恢复覆盖隔离测试 | AP SFTP、两台真实设备断网续传和原生文件选择 |
| P2 Electron | 三个逻辑视口完成路由及溢出检查，源码构建通过 | 真实用户独立操作及正式安装态 |

## 证据入口

- [设备协议实测](REAL_DEVICE_TEST_REPORT.md)、[设备档案](DEVICE_ARCHIVE_ACCEPTANCE.md)、[任务中心](TASK_CENTER_ACCEPTANCE.md)、[无线](WIRELESS_ACCEPTANCE.md)
- [轨旁 AP](TRACKSIDE_AP_ACCEPTANCE.md)、[控制台](CONSOLE_ACCEPTANCE.md)、[Ground](GROUND_ACCEPTANCE.md)、[SFTP](SFTP_ACCEPTANCE.md)
- [UI](UI_ACCEPTANCE.md)、[回归与安装包门禁](REGRESSION_TEST_REPORT.md)
- [十个项目源码矩阵](OPEN_SOURCE_PROJECT_MATRIX.md)、[许可证审计](OPEN_SOURCE_LICENSE_AUDIT.md)

研究落实到设备命令与单设备结果、原始记录与派生投影、文件中断和校验处理。正式安装包未生成。生产数据与真实开发业务数据影响均为 0，业务数据库删除 0。阶段验收建议按表中尚未覆盖的实机写入、现场数据及人工 GUI 项逐项验收。
