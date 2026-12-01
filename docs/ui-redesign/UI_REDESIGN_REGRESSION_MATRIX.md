# 工作台回归矩阵

最新阶段证据见[工作台迁移进度](UI_REDESIGN_PROGRESS.md)。自动化、隔离实机与现场验收分别记录。

| 阶段 | 本轮回归 | Electron 验收 |
| --- | --- | --- |
| UI-2 | Renderer 56、Python 177、Electron 5 | 删除提示、分组移动、凭据保存与查看、SSH 回环交互、CSV API。其余业务组合 PARTIAL |
| UI-3 | Renderer 37、Python 32 | AC 上下文、FIT-AP 跳转和四种部署模式。现场无线组合 PARTIAL |
| UI-4 | Renderer 70、Python 14 | 存量 MESH 会话与分析上下文。指标组合及百万级样本 PARTIAL |
| UI-5 | Renderer 36、Python 49 | 从任务定位日志。任务类型和审计组合 PARTIAL |
| UI-6 | Renderer 64、Python 46 | 地面值守、归档与车载 MR 导航。实时采集组合 PARTIAL |
| UI-7 | Renderer 22 | 开源许可与关于的路由恢复。其余业务页面 PARTIAL |
| UI-8 | 完整 Renderer 1,699、完整 Electron 343、定向 Python 68 | 31 个当前启用路由、面板焦点、双分辨率、托盘启停、单屏最大化还原。跨屏与长时运行 PARTIAL |

此前轮次证据保留如下。

| 范围 | 最新状态 | 验证 |
| --- | --- | --- |
| Shell、设备、AC、任务 | PASS | Renderer 定向 133 项，TypeScript 通过 |
| 组织、删除预检、AP 关联 | PASS | Python 定向 43 项，加入重命名断言后的组织套件 4 项 |
| Electron 工作区 | PASS | 3 项测试，Electron TypeScript 通过 |
| Windows 单屏窗口管理 | PASS | 主窗口 DPI 96，原生最大化、还原、调整尺寸 |
| Electron 设备右栏 | PASS | 只读开发局点，设备列表打开右栏、显示档案入口、关闭 |
| Electron FIT-AP 与任务 | PARTIAL | FIT-AP 当前局点零行，底栏任务点击未完成 |
| 开发数据写入及跨屏 | PARTIAL | 详见[问题记录](UI_REDESIGN_ISSUES.md) |
