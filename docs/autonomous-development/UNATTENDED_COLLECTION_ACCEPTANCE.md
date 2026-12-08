# 无人值守采集验收

## 设置页手动重启

源码 Electron 在隔离运行根以 1920×1080、2560×1440 渲染视口操作设置页，点击「立即重启」，再点击确认弹窗中的「立即重启」。两次操作都通过受控 IPC 退出、排空 Backend 和启动新进程。DevTools 进程标识由测试逐次核对。先前脚本按「确认」定位按钮而未提交重启请求，此次使用产品实际文案后通过，保留原产品入口。

Electron 日志记录 Backend 停止时连接数为 0，两种尺寸均恢复到交互状态。重启后设备 LLDP 历史仍可查到原故障的四条处理记录和另一次新故障。真实 Backend 的 AP 运行上下文接口在每次重启后均返回 `ready`，规范化 MAC 匹配同一合成 AP。隔离设备库的 SQLite `integrity_check` 返回 `ok`，`foreign_key_check` 无记录。

本机复核证据位于 Workspace 内 `test-data/NetConsole/lldp-electron-20261208/`，其中包含两种尺寸的确认截图、进程标识、AP 接口回执、故障记录截图与 SQLite 结果。

杭州 9 号线和 10 号线另用各自的隔离候选库进行 Electron 只读业务验收，分别使用 1920×1080 和 2560×1440 渲染视口。两条线路在手动重启前后均打开设备档案与组织结构页面。杭州 9 号线验证结束后关闭运行实例，再通过隔离配置选择杭州 10 号线并单独启动。现场采集处于禁用状态。本机记录和截图位于 Workspace 内 `test-data/NetConsole/v124-hangzhou-final/`。

## 1.5.24 本轮兼容性复核

Syslog 字段验证、心跳回放与故障恢复、调度时序、FleetPing、Quick Ping 和 fping v5 的自动化用例全部通过。十三个协议及无人值守测试模块合计 253 项通过。HCL 在线回包引用前轮证据，现场切换和长时间运行仍为 `NOT VERIFIED`。

## Phase 2 定向复核

现有 HCL FleetPing 脚本在新的隔离运行根复测两个实验虚拟目标，收到 10 次正常回包，丢包和警告均为 0。停止成功，worker 数为 0，等待一个采样周期后计数保持稳定。证据位于 Workspace 的 `test-data/NetConsole/phase2-hcl-c34c28d11df24d39bd16d29978d85601/live-hcl-fleet.json`。

下文六组无人值守相关模块纳入本轮 260 项定向通过结果。400 IP 合成探针复测仍产生 1,200 个样本、34 个分片与 400 条故障持久化记录。800 IP 合成探针产生 2,400 个样本、67 个分片和 800 条故障持久化记录。安装版与 Portable 重启、现场主备切换及长稳运行仍为 `NOT VERIFIED`。

## 前轮验收记录

本轮运行 test_ac_mesh_link_resident_polling、test_ac_mesh_link_refresh_job、test_udp_syslog_reliable_spool、test_ground_unattended_syslog_field_validation、test_ground_unattended_heartbeat_resident、test_ground_heartbeat_phase21_recovery。110 项通过，1 条 Starlette 测试客户端弃用提示。

400 个 IP 的模拟负载产生 1,200 个样本。34 个分片，故障队列峰值 800，持久化故障记录 400 条。该用例使用合成探针。HCL FleetPing 对真实运行的两个虚拟设备取得 10 次正常回包，停止一个周期后采样计数稳定，worker 为 0。真实 UDP 套接字实收 402 条，重启接收器后第 403 条可正常定位。

AP 身份查询和工程上下文复用同一 Core，实测指标见 AP_IDENTITY_RESOLUTION.md 和 SHARED_RUNTIME_CACHE_ACCEPTANCE.md。安装版与 Portable 的重启、长稳运行和现场主备切换为 NOT VERIFIED。
