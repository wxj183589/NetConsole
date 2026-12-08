# 1.5.24 采集回归结果

| 范围 | 结果 | 证据 |
| --- | --- | --- |
| 解析、设备 golden、SNMP、AP 部分失败、心跳时序 | PASS | pytest 共 158 项，覆盖 test_mesh_log_analysis、test_h3c_parsers、test_device_inventory_replay、test_device_snmp、test_fit_ap_optical_partial_success、test_heartbeat_scheduler_timing |
| AC MESH 驻留/任务、可靠 Syslog、心跳恢复 | PASS | 六组定向测试 110 项，详情见 UNATTENDED_COLLECTION_ACCEPTANCE.md |
| HCL AP 管理 | PASS | AC 返回 2 台 FIT-AP，实验 AC 接受远程控制台命令，两台 AP 随后均返回 success |
| AP 收光最新值 | PASS（隔离库） | 独立进程重新打开 SQLite，读出两个 AP 侧最新值。侧别 AP，源 ap_optical_diag，RX 20 |
| AP 历史 | PASS（隔离 HCL 库，单端点重采） | 重采一台 WA6320 后从独立 Python 进程重开 SQLite，读回 `optical_current` 的 AP 侧最新值及 1 条 `optical_history` sample；`AcRepository.list_fit_ap_optical_history()` 返回同一记录。另一台 AP 未在本轮重采 |
| 交换机收光 | PARTIAL（采集解析） | S6850 共 55 个有效 RX、两个 LLDP 邻居。尚未对交换机光模块端点执行本轮 SQLite 写入与重启读回 |

原始命令 profile、parsers 和 adapters/h3c 与 8ba3edc3 比较无 diff。AC 编排服务的相关差异为按源版本更新身份索引，以及传递交换机端点 ID 和真实采集时间。实验配置操作仅作用于已识别的 HCL AC。

九站候选及 689 个 SQLite 库校验通过。生产部署仍受端到端验收约束。

## 2026-12-08 光衰采样历史修正

本轮按补充要求修正历史语义：每个有效 AP 或交换机端点采样均在同一事务插入 optical_history，当前读投影同时 UPSERT。首次有效采样也入历史。重复值以 change_kind=sample 保留，值变化为 change_kind=change。成功和失败仍分开处理，失败不写有效采样且保留上一有效端点值。已移除自动截断最新 10 条的路径。当前策略保留已提交历史，归档或清理需独立审批和备份方案，不能由瘦身任务隐式执行。

真实 HCL 完整 AC 光衰采集对两台 WA6320 返回 2/2 成功，采集运行标识 b86baadb-4346-4a5b-a74e-8a6b8d8ff924。后续隔离库重采仅对一台 AP 完成历史事务、进程重启读回。光衰读取来自 FIT-AP 直连端，交换机光衰未混入。双侧历史均已通过仓储定向测试，交换机端点实采入库读回仍 NOT VERIFIED。
