# Phase 2 源码验收

**PARTIAL，可进入范围明确的普通运维试用。** 第一阶段的 16 条旧路由均已实施页内改动，另改进设备管理、档案、任务与日志的操作衔接。35 条完整路由清单、覆盖口径和逐项状态见 [实施进度](UI_UX_PHASE2_PROGRESS.md)。

- 在开发 Electron 中双尺寸打开 34/35 条实际页面，保存 68 张路由截图。隔离演示配置拒绝 AP 扩展页，未改动功能授权。保护现有导航别名。
- 设备任务失败和重试、返回档案、回环 SFTP 按实际执行记录和磁盘结果验证。轨旁 AP 已关联光衰和可播放归档缺少合格夹具。操作与复验边界见 [工作流矩阵](UI_UX_PHASE2_WORKFLOW_MATRIX.md)。
- 后端定向测试 209 项、Renderer 776 项、Electron 定向 17 项通过。文档门禁单独复验 13 项通过。Electron 主进程、预加载和 Renderer 开发构建通过。Renderer 测试仍有未模拟的本机 3000 端口请求日志，构建仍有既有 CSS highlight 和大 chunk 警告。

## 性能观察

同一采集脚本记录路由导航到两帧后与随后约 425 ms 内的 API 请求。Phase 1 开着源码热更新，部分基线样本被刷新干扰，且两次机器负载未严格控制。可用的 1920×1080 单次样本中，FIT-AP 329→333 ms（4→4 次请求），地面回放 69→62 ms（2→2 次），设备管理 98→341 ms（4→4 次），首页 44→41 ms（5→10 次）。设备管理耗时及首页请求数变化需要稳定环境重复采样。大表格滚动、长时请求及实际工作量性能仍待验。基线（Workspace 路径 `reports/tests/legacy-ui-ux-phase2/baseline.json`） · 候选（Workspace 路径 `reports/tests/legacy-ui-ux-phase2/candidate.json`）

未改生产数据、设备配置、SQLite Schema 或安装制品。实机数据及普通运维人员独立完成常用流程需最终用户验收。
