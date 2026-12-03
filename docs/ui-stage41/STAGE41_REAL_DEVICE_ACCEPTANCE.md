# Stage 4.1 真实设备验收

AC 及交换机通过现有 Netmiko SSH 适配器核实型号和版本。AC 已验证只接入一台 WA6320-HCL 实验 AP。在 AC 的 probe 视图启用 FIT-AP 远程控制台后，其实际 Telnet 鉴权和查询成功。该实验接入保留在运行态。

五类只读列由真实 Worker 执行。配置备份保存实际快照，诊断记录命令、回显状态和耗时，交换机光衰与 LLDP 得到持久化解析记录，自定义模板执行变量循环和条件分支。凭据留在隔离测试配置。

证据目录 `reports/tests/ui-stage41-task-execution`，包括 `live-device.json`、`fit-ap-access.json` 和 `ac-and-log-export.json`。现场设备验证独立保留。
