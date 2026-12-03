# Stage 4.1 实验设备矩阵

| 项目 | 虚拟 AC WX5540H-HCL | 虚拟交换机 S6850 | 虚拟 FIT-AP WA6320-HCL |
| --- | --- | --- | --- |
| 管理连接 | SSH PASS | SSH PASS | Telnet PASS，需 AC 开启远程登录 |
| 配置备份 | PASS | PASS | PASS |
| 诊断 | PASS | PASS | PASS |
| 光衰 | PASS，独立 AC/FIT-AP 入口写入 1 条 AP 光衰 | PASS，55 条接口记录 | 通用任务入口不适用 |
| LLDP | 通用任务入口不适用 | PASS，2 条邻居 | 通用任务入口不适用 |
| 自定义只读 | PASS | PASS | 后端不支持该组合 |
| 实验配置变更 | 当前不适用 | 运行态设备名称下发及恢复通过 | 当前不适用 |

设备身份、任务 ID、返回状态、快照索引和日志计数见 `live-device.json`。样本全部来自用户指定虚拟设备。
