# UI Stage 4 任务系统现状

## 基线与范围

2026-12-03 从 GitHub main `c1fec85804fbf780801f00d88f5cb60c2a8f1ac4` 建立 `codex-A/ui-stage4-task-center`。主工作树为 detached HEAD，已有未跟踪发布验收目录。专项采用登记 Worktree。产品版本保留 1.5.21。

## 执行与数据链路

| 层 | 当前实现与事实边界 |
| --- | --- |
| 前端入口 | `JobCenterView.vue` 供任务中心和部分设备任务入口复用。全局浮层和工作台共用 `TaskDetailDrawer.vue` 与 `stores/tasks.ts`。日志维护中的 `TaskLogsPanel.vue` 读取同一任务日志接口。 |
| 创建与逐设备结果 | `DeviceTaskCreateDialog.vue` 调用 `api/deviceOperations.ts`。`DeviceTaskResultDialog.vue` 使用设备结果接口、当前台账补全、现有失败重试和用户文件交互流程。 |
| HTTP 读取 | `job_center_router.py` 解读 DTO 和 expected_site，`JobCenterQueryService` 只读访问当前局点任务数据库，投影列表、单任务详情、业务结果、日志、下载和取消能力。 |
| HTTP 写入 | `device_operations_router.py` 交给 `DeviceTaskApplicationService`。服务解析设备、分组和组织，校验目标数量、站点和已保存模板版本。到期计划沿用现有服务调度，取消按任务类型和可取消标记处理。 |
| 队列与执行 | `TaskApplicationService`、任务运行时与 LocalProcessAdapter 对接 Worker。设备任务通过现有并发池、JobContext 取消点和超时边界运行。任务类型选择已存在的厂商角色、安全命令、Netmiko/SSH 或 FIT-AP Telnet 适配。 |
| 状态机 | PENDING、STARTING、RUNNING、STOPPING、COMPLETED、FAILED、CANCELLED 是核心生命周期。业务投影另有 SUCCESS、PARTIAL_SUCCESS、FAILED、WARNING 等。设备超时表现为设备失败原因，未发现通用 TIMEOUT 生命周期。 |
| 结果持久化 | 任务快照与事件由站点 TaskRepository 持久化。结构化结果使用结果引用和相应摘要，兼容历史内嵌结果。配置快照、原始采集与最终业务记录各用原有业务存储。 |
| 更新与多窗口 | 每个 Renderer 的 Pinia Store 保持既有 `/ws/tasks` 连接和重连，事件标识 task_id。详情及日志由站点上下文、请求代数和选中任务约束。多窗口继续沿用 Electron 原生工作区和局点广播。 |

## SmartHub 对照

查阅本机 `h3cai-smarthub/research/UI_INTERACTION_FLOW.md` 及 `research/evidence/web` 中已有页面与静态证据。智能配置、配置备份、监控助手均采用任务、执行记录、逐设备记录和调度的结构。版本升级另外记录阶段。目标选择、模板、运行设置、结果详情和导出有可复用的业务组织方式。本机 SmartHub 原版入口连接被拒。实际启动既有离线参考环境并操作智能配置预览、配置备份 Mock 任务。监控助手和版本升级参考服务只有可读 API，分别核实监控模板和升级模板、检查项与制品字段。告警对比的原版登录态行为仍待确认。参考模块的扩展字段和 Mock 结果不能证明原版行为。截图及记录位于 `reports/tests/ui-stage4-task-center` 的 `reference-*.png` 与 `smarthub-reference-actions.json`。

## 共享契约影响审计

- Registry 最低等级 L4，区域为 task-center 和 history-store-retirement。写入、快照、事件顺序、终态、结果引用、Artifact、取消、Worker 和会话协议均沿用原实现。改动集中在查询参数、独立的工作台摘要 DTO（原 `/summary` 响应保留）、日志 `before_sequence` 参数和 Renderer 消费。
- 读取消费者包括设备、AC/FIT-AP、配置采集、文件、导出、MESH、Ground、Online MR、轨旁 AP、网络工具及 Electron Task Notification。日志和状态可从历史记录恢复。旧请求参数与原摘要字段保持兼容。
- 详情 Store 以任务、站点及请求代数隔离过期响应。切换、隐藏或释放最后一个消费者时停用相应日志刷新。导出沿用既有 Artifact 与失败重试入口。
- 主仓库及现有登记工作树保持原状。专项分支从远端主线独立开发，最终整合提交仍需跑 Registry 的消费者套件、Functional Full Gate 和桌面验收。
