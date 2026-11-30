# Phase 5.8.4 缺口盘点

核对本地及远端 `main` 为 `480fa720`，DevStatus 为 `c07b8cc`。历史证据来自 Phase 5.8.1 交付、Phase 5.8.2 产品报告和 Phase 5.8.3 DevStatus 验收。

| 模块 | 基线状态 | 缺失证据或实现 |
| --- | --- | --- |
| 设备档案 | PASS（历史 API） | AC、SW、FIT-AP 配置快照、差异、ZIP 已通过。本轮关注桌面操作和交叉链接 |
| 设备任务 | PARTIAL | 配置采集、部分成功、重试及导出有证据。待审阅配置生成与实机下发是独立入口 |
| 无线迁移 | BLOCKED | 已知实验清单只有一台 AC，需第二台控制器和迁移前后证据 |
| 本地文件与远端文件 | PARTIAL | AC、SW 已实测 SFTP。FIT-AP 已确认 Telnet 和文件目录，待独立文件协议与认证证据 |
| 轨旁 AP | PARTIAL | 保留自动归属及有效变化历史。缺少可控的现场异常与恢复链路 |
| Ground | PARTIAL | HZL9、HZL10 历史分页与原始导出已有证据。需要核对活动 Run 分离和大样本查询 |
| 控制台 | PARTIAL | 取消和宏有自动化覆盖。多窗口端到端交互仍待补验 |
| 页面加载 | PARTIAL | 已有共享导航反馈和档案列表加载器。需要继续检查过期响应、页面生命周期和故障恢复 |
| COM | DEFERRED | 按本阶段要求延期 |
| Workspace | PASS | 布局检查通过，阶段工作树已登记 |

复用 Phase 5.8.2 的十个开源项目对照。本轮沿用 NetBox 的设备档案职责、eNMS 的设备任务及单设备结果拆分、LibreNMS 对观测及历史状态的区分。[开源研究矩阵](../phase582/OPEN_SOURCE_PROJECT_MATRIX.md)
