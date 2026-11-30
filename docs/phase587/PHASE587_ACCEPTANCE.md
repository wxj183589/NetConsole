# Phase 5.8.7 交付验收

本阶段将 Renderer 稳定性、页面加载、设备档案、定时重启和源码桌面覆盖纳入统一验收。产品基线为 `c7aac6d7`。

| 验收 | 对应证据 |
| --- | --- |
| 500 次导航后的首次刷新、100 次刷新、100 次开合、持续混合运行与内存 | [Renderer 内存](PHASE587_RENDERER_MEMORY_REPORT.md) |
| 路由清单、两种视口、返回与重试 | [源码 Electron](PHASE587_ELECTRON_ACCEPTANCE.md) |
| API 超时与取消、页面读取状态、定向自动化 | [页面加载](PHASE587_LOADING_PERFORMANCE_REPORT.md) |
| 同一源码 Electron 的双局点验证 | [设备档案](PHASE587_DEVICE_ARCHIVE_ACCEPTANCE.md) |
| 本机时间调度、手动重启和恢复 | [安全重启](PHASE587_SCHEDULED_RESTART_REPORT.md) |
| 变更影响、专项与范围 | [交付进度](PHASE587_PROGRESS.md) |

本轮使用合成数据，生产数据库、真实开发库、历史原始归档和真实设备配置无写入。正式发布和安装态按阶段范围延期。阶段结论、实际 Full Gate 提交、主线和 DevStatus 记录见独立 DevStatus 交接与 Workspace 测试证据。
