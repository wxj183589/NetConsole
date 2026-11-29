# LibreNMS 轮询、失效与最后有效值

固定提交 `3c658c30`。调度器按 poller group 将发现与轮询投递至相应队列；已知没有工作节点时保留设备的待处理状态并报告。PollDevice 在执行时再次检查设备仍存在且归本组。NetConsole 地域采集可在写回前核对设备、端口和本次站点上下文。[派工](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/app/Jobs/DispatchPollingWork.php) · [轮询](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/app/Jobs/PollDevice.php)

Sensors 对连接异常跳过相应采集方法。然而 SNMP 成功响应中遗漏的已知传感器在此版本可能写入 0，-32768 或 NaN 也会转成 0。时序库独立记录指标；关系模型 previous/current/lastupdate 只在值变化时更新，阈值跨越另发事件。光功率中 0 dBm 是可能的有效值，缺失返回必须保留其原始状态。[poll、recordValue、convertValue 与 logThresholds](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/Sensors.php)

| 接口样本序列 | NetConsole 对应的验收要求 |
| --- | --- |
| 相同值连续采集成功 | 最后成功时间更新，有效变化历史条数不增加 |
| 缺值、认证失败或命令超时 | 记录本次失败，保留上次有效 dBm、来源和时间 |
| 设备离线、数据过期 | 离线由连接证据判定，过期由有效样本年龄判定 |
| 越限后恢复 | 对同一设备和规范接口记录值、时间、阈值、AP 关系和恢复状态 |

CPU、内存、端口、传感器、VLAN、FDB、ARP 分模块建模。Syslog 与告警各有数据路径。健康页展示传感器数据，API 由独立路由提供。NetConsole 复用自己的 H3C 能力驱动及光衰历史。[CPU](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/Processors.php) · [内存](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/Mempools.php) · [端口](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/app/Models/Port.php) · [MAC](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/FdbTable.php) · [ARP](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/ArpTable.php) · [VLAN](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/Vlans.php) · [Syslog](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/app/Models/Syslog.php) · [告警](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/app/Listeners/CheckAlerts.php) · [健康页](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/resources/views/device/tabs/health/sensors.blade.php) · [API](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/routes/api.php)

真实读数与异常恢复的证据见[轨旁 AP 验收](TRACKSIDE_AP_ACCEPTANCE.md)。
