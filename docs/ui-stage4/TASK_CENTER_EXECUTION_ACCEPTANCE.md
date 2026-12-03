# UI Stage 4 执行验收

## 真实源码 Electron 隔离运行

- 从任务中心进入创建向导，选择任务类型、局点范围、参数并预览。真实 API 返回 202，7 台合成设备的定时计划写入隔离根。随后通过定时计划界面取消。验证覆盖提交与计划取消，测试期间无设备访问。
- 两个合成活动任务共存。切换任务检查任务 ID、进度和日志归属。进度来自后端 1/3，报告 33%。合成部分成功记录显示成功 2、失败 1。
- 配置备份分类返回兼容的历史配置收集任务。跨模块范围仍使用当前局点。

## 自动化设备执行证据

`tests/test_device_task_center.py` 的 Worker/适配器隔离测试覆盖多设备汇总、全部成功、部分成功、全部失败、模拟命令超时、取消、失败设备重试、配置模板、诊断和 LLDP 错误归因。命令响应由测试环境控制。另用真实设备任务 API、Job handler 和结果服务贯通五项隔离采集任务。连接适配调用由合成 collector 替代。配置备份、光衰和自定义命令各两台成功，诊断在一台模拟超时后部分成功并单台重试成功，LLDP 两台模拟超时后均失败。结果详见 `offline-execution-matrix.json`。现场逐类型执行和配置差异 GUI 仍待验收。

通用配置下发为 **NOT IMPLEMENTED**。生成待审阅配置与已有模拟升级仍受各自的 Feature Gate。生产设备实测为 **NOT AVAILABLE**。按任务 ID、范围、关联设备或错误搜索使用可检索字段。完整多设备逐项倒查、分组和组织成员的提交前资格预检，仍受现有后端契约限制。

证据位于 Workspace 测试报告目录 `reports/tests/ui-stage4-task-center`，包含 `wizard-preview.png`、`wizard-scheduled.png`、`wizard-schedule-cancelled.png`、`parallel.png`、`category.png` 和 `electron-results.json`。
