# 真实虚拟设备验收

2026-12-03 使用本地虚拟 H3C S6850。真实 Worker 完成两个物理接口的预览、备份、写入、读回及独立恢复。每次配置写入均为运行态描述操作。

| 项目 | 证据 |
| --- | --- |
| 接口 | Ten-GigabitEthernet1/0/51 和 Ten-GigabitEthernet1/0/52 |
| 模板 | Jinja2 循环和条件将两接口描述从空值变更为 `NC Stage42 lab` |
| 下发 | `device-deploy-56ada6204f6b328b6db23fab4fc87ca9`，回读两个描述一致，运行快照 ID 为 1，SHA-256 与确认基线相同 |
| 独立恢复 | 每个接口生成 `undo description` 并通过第二次预览和确认，恢复任务为 `device-deploy-bb83980c397dff925d56cb768ed86a3c`，两个回读描述为空 |
| 原始和恢复后的 SHA-256 | `989371f4aa446c1a27500fd20d92c9bb98e7450a71f3486afe65590dd89e2d41` |
| 应用界面 | 源码 Electron 深色主题下 1920×1080 和 2560×1440 显示已持久化的实机任务结果 |

验收文件位于 Workspace 的 `reports/tests/ui-stage42-config-deployment`。`live-final.json` 记录加入备份摘要校验后的重新下发与恢复。`live-capabilities.json` 记录 AC、SW、FIT-AP 登录和配置资格。`live-regression.json` 记录五类真实只读任务，备份和诊断覆盖三台设备，光衰和 LLDP 覆盖 SW，自定义采集覆盖 AC 和 SW。自动回滚故障证据见 [故障注入](STAGE42_FAILURE_INJECTION.md)。
