# UI Stage 4 最终验收

任务状态 **PARTIAL**。约定的隔离源码 Electron 流程和 Functional Full Gate 已通过。现场设备执行、SmartHub 原版登录态对照和用户最终验收待完成。

## 基线

- GitHub main 为 `c1fec85804fbf780801f00d88f5cb60c2a8f1ac4`。
- 产品专项分支为 `codex-A/ui-stage4-task-center`，版本 1.5.21。
- 代码验收候选为 `759d7464b86a9d3213e2e1ac721d51f08526023f`。验收报告提交只更新 Markdown。

## 功能与现场边界

- 工作台使用真实局点统计、服务端筛选分页、沿用统一表格和详情组件。任务分类兼容历史配置收集名称。表头排序作用于当前页。创建日期筛选使用持久化日期。
- 创建向导调用现有设备、范围、Jinja2 预览和计划接口。隔离 Electron 创建并取消七台合成设备的计划。五种只读任务通过 API、Worker 与结果接口模拟执行，覆盖全部成功、部分成功、全部失败、模拟超时及失败设备重试。
- 任务详细日志采用现有 WebSocket 事件触发查询。验证真实事件、任务切换、关闭、重连、历史分页、刷新和短时内存。设备日志入口从逐设备执行结果联动，按事件自带的设备 ID 过滤当前历史页。
- 真实源码 Electron 使用 1920×1080、2560×1440 两种渲染视口，验证独立工作区窗口的深链接和主题。Feega 0.5.1 实测样式写入、HMR 和撤销。
- 通用配置下发为 **NOT IMPLEMENTED**。任务日志专用导出、分组/组织提交前逐设备资格预检、历史多设备结果倒查和跨页排序尚无完整契约。真实设备、真实配置差异 GUI、原版 SmartHub 登录态和长时内存为 **NOT VERIFIED**。

## 质量门禁

| 检查 | 结果 |
| --- | --- |
| Functional Full Gate | PASS，10 套全过 |
| Python | 全量 6100 通过，3 跳过。定向 166 通过 |
| Renderer | 全量 234 文件、1717 测试通过。定向 74 通过 |
| Electron | 43 文件、345 测试通过。源码 Electron 隔离交互 8 项通过 |
| TypeScript | Renderer 和 Electron 通过 |
| 构建 | Renderer 与 Electron 通过 |
| Architecture | 12 项通过，零未豁免 finding |
| Main Contract | 12 项通过 |
| Ruff / Workspace Layout / Docs / Git Diff | 通过 |

证据目录为 `D:/study/NetConsole-Workspace/reports/tests/ui-stage4-task-center`。主门禁文本和结构化报告为 `full-gate-759d7464.log`、`full-gate-759d7464.json`。执行矩阵、实时 Feega、双分辨率和交互证据见本目录的专项报告。

## 数据与交接

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`，真实开发数据与设备配置写入均为 0。试验时使用的工作树、报告和隔离数据已登记。在用户验收及后续集成前保留专项分支。集成后在最终主线提交复验变更影响和质量门禁。
