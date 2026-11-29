# Phase 5.8.2 回归测试

| 层级 | 结果 | 范围 |
| --- | --- | --- |
| Python 定向合并批次 | 302 PASS | Ground 历史查询与导出、Heartbeat、轨旁 Web 与运行一致性、光衰历史、设备任务、SFTP、H3C 解析 |
| Renderer Ground 与导出入口 | 14 PASS | Ground 回放与产品导出入口契约 |
| 任务、控制台、文件专项 | 156 Python、46 Renderer、5 Electron PASS | 测试覆盖与 Python 合并批次部分重叠 |
| SFTP 短读专项 | 45 PASS | 新增 5 项短读回归，包含受管文件及本机 Paramiko 测试 |
| 源码构建 | PASS | Electron Main/Preload typecheck 和构建，Vue typecheck 和 Vite 构建 |
| Workspace 布局 | FAIL | 既有仓库根 `build`、`node_modules`，两个未管理工作树目录和三个未登记 temp 容器 |
| 正式安装包、主线发布 | BLOCKED | 布局门仍失败，阶段分支独立交付，等待主线正式门禁 |

Change Impact 为 L3，命中 Task/Job 与 Export。影响设备、AC/FIT-AP、配置采集、文件、Ground、MESH、网络工具、Online MR、轨旁等消费者。重点核对既有 Job 状态与重试、Artifact 保留及导出调用入口。用户要求定向测试，未运行主线全套消费者矩阵。主线集成必须重跑 Registry 的 Electron Contract、Main Contract Smoke、Python Full 与 Renderer Full。各专项计数有交叉，以单次报告为准。
