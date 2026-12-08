# 无人值守采集验收

## Phase 2 定向复核

现有 HCL FleetPing 脚本在新的隔离运行根复测两个实验虚拟目标，收到 10 次正常回包，丢包和警告均为 0。停止成功，worker 数为 0，等待一个采样周期后计数保持稳定。证据位于 Workspace 的 `test-data/NetConsole/phase2-hcl-c34c28d11df24d39bd16d29978d85601/live-hcl-fleet.json`。

下文六组无人值守相关模块纳入本轮 260 项定向通过结果。400 IP 合成探针复测仍产生 1,200 个样本、34 个分片与 400 条故障持久化记录。800 IP 合成探针产生 2,400 个样本、67 个分片和 800 条故障持久化记录。安装版与 Portable 重启、现场主备切换及长稳运行仍为 `NOT VERIFIED`。

## 前轮验收记录

本轮运行 test_ac_mesh_link_resident_polling、test_ac_mesh_link_refresh_job、test_udp_syslog_reliable_spool、test_ground_unattended_syslog_field_validation、test_ground_unattended_heartbeat_resident、test_ground_heartbeat_phase21_recovery。110 项通过，1 条 Starlette 测试客户端弃用提示。

400 个 IP 的模拟负载产生 1,200 个样本。34 个分片，故障队列峰值 800，持久化故障记录 400 条。该用例使用合成探针。HCL FleetPing 对真实运行的两个虚拟设备取得 10 次正常回包，停止一个周期后采样计数稳定，worker 为 0。真实 UDP 套接字实收 402 条，重启接收器后第 403 条可正常定位。

AP 身份查询和工程上下文复用同一 Core，实测指标见 AP_IDENTITY_RESOLUTION.md 和 SHARED_RUNTIME_CACHE_ACCEPTANCE.md。安装版与 Portable 的重启、长稳运行和现场主备切换为 NOT VERIFIED。
