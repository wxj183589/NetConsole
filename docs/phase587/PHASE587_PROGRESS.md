# Phase 5.8.7 进度与变更影响

## 基线

- 产品开始于 `c7aac6d7`，本地与 GitHub main 一致。`9d70d183` 和设备档案分组 `f7e1a09e` 均已在该提交的历史中。
- DevStatus 起点为 `1f3ae97`，包含 Phase 5.8.6 验收记录 `00c4248` 和设备档案交付 `54b7e51`。
- Phase 5.8.6 的高压失败和常速 60 分钟通过属于不同证据。前者的首次刷新崩溃发生在 500 次连续导航后，后者使用候选 Renderer、基线 Electron Main 和后端运行 300 步。
- 开始时 Workspace Layout 通过。主机规则仅作读取。生产库、真实开发业务数据库、历史归档和真实设备配置均排除写入。

## 工作范围

| 专项 | Owner | 路径与消费者 | 证据 |
| --- | --- | --- | --- |
| Renderer 稳定性 | Renderer 专项 | Renderer 共享路由、组件生命周期、内存取证 | [内存报告](PHASE587_RENDERER_MEMORY_REPORT.md) |
| 页面加载与集成 | codex-A | API client、页面读取协调、任务中心、AC、Ground、配置历史、本地文件 | [加载报告](PHASE587_LOADING_PERFORMANCE_REPORT.md) |
| 设备档案 | Device Archive 专项 | 设备管理、档案列表、分组统计、局点隔离、服务端分页、UUID | [档案验收](PHASE587_DEVICE_ARCHIVE_ACCEPTANCE.md) |
| 自动重启 | Restart 专项 | 后端接纳门禁、Ground 排空、Electron 退出与恢复、设置 | [重启报告](PHASE587_SCHEDULED_RESTART_REPORT.md) |
| 回归与交付 | codex-A | Worktree 集成、源码 Electron、Full Gate、Git、DevStatus | [验收](PHASE587_ACCEPTANCE.md) |

## 共享契约

风险为 L4。Renderer API 的更改覆盖所有使用该客户端的页面与重启后的鉴权重绑。发往后端的原有业务参数保持各领域约定。具有自定义 HTTP 选项或取消信号的读请求保持独立。标准读取按 HTTP 方法、运行时 URL、会话令牌和超时共享在途结果。

页面读取状态由页面组件拥有。任务读取按局点和搜索条件、一对文件窗格按文件根和目录、配置快照按设备 ID 和类型切换。已有业务 schema、设备 UUID、快照引用和导出文件格式沿用。地面实时与回放继续复用 Ground 数据入口，页离开时停止页面轮询并取消读操作。

Electron 安全重启复用 ticket 和已有后端排空逻辑。设置由 Electron UI preference 存储，重启恢复后由健康可交互事件确认。相关消费者为 Renderer 生命周期与 Bridge、Backend 管理、后台任务、Ground Raw/Parser/SQLite 队列和系统设置。产品 Full Gate 还需覆盖 Registry 登记的 Renderer 和 Electron 契约。

共享 API 和加载页面由总控负责，独立专题工作树分别提交。集成后复跑门禁，使用独立运行根验证源码桌面行为。
