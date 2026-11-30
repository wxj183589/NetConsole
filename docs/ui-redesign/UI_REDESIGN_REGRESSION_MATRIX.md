# 工作台回归矩阵

最新本轮证据见[阶段报告](PHASE_UI_1_REPORT.md)。此前轮次结果保留如下。

| 范围 | 最新状态 | 验证 |
| --- | --- | --- |
| Shell、设备、AC、任务 | PASS | Renderer 定向 133 项，TypeScript 通过 |
| 组织、删除预检、AP 关联 | PASS | Python 定向 43 项，加入重命名断言后的组织套件 4 项 |
| Electron 工作区 | PASS | 3 项测试，Electron TypeScript 通过 |
| Windows 单屏窗口管理 | PASS | 主窗口 DPI 96，原生最大化、还原、调整尺寸 |
| Electron 设备右栏 | PASS | 只读开发局点，设备列表打开右栏、显示档案入口、关闭 |
| Electron FIT-AP 与任务 | PARTIAL | FIT-AP 当前局点零行，底栏任务点击未完成 |
| 开发数据写入及跨屏 | PARTIAL | 详见[问题记录](UI_REDESIGN_ISSUES.md) |
