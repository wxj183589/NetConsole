# 无人值守采集验收

本轮运行 test_ac_mesh_link_resident_polling、test_ac_mesh_link_refresh_job、test_udp_syslog_reliable_spool、test_ground_unattended_syslog_field_validation、test_ground_unattended_heartbeat_resident、test_ground_heartbeat_phase21_recovery。110 项通过，1 条 Starlette 测试客户端弃用提示。

400 个 IP 的模拟负载产生 1,200 个样本。34 个分片，故障队列峰值 800，持久化故障记录 400 条。该用例使用合成探针。HCL FleetPing 对真实运行的两个虚拟设备取得 10 次正常回包，停止一个周期后采样计数稳定，worker 为 0。真实 UDP 套接字实收 402 条，重启接收器后第 403 条可正常定位。

AP 身份查询和工程上下文复用同一 Core，实测指标见 AP_IDENTITY_RESOLUTION.md 和 SHARED_RUNTIME_CACHE_ACCEPTANCE.md。安装版与 Portable 的重启、长稳运行和现场主备切换为 NOT VERIFIED。
