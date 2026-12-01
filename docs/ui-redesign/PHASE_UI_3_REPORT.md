# Phase UI-3 AC 与 FIT-AP

状态 **PARTIAL**。AC 列表使用已有部署 API 和设备 UUID，新增可切换和关闭的控制器上下文右栏。设备档案和 FIT-AP 资源沿用既有路由和 Feature Gate。

| 验收项 | 状态 | 证据 |
| --- | --- | --- |
| AC 列表与右栏 | PASS | 真实 Electron 从隔离验收副本读取 3 台控制器，切换两台对象并关闭面板。1920×1080 和 2560×1440 截图见 Workspace `reports/tests/ui-3`。 |
| AC 到 FIT-AP | PASS | 控制器右栏跳转保留 AC UUID，资源页读到 AP 记录，详情右栏显示序列号。 |
| 定向回归 | PASS | Renderer 37 项、Python 32 项，Renderer TypeScript 与构建通过。 |
| 部署模式与无线现场验证 | PARTIAL | 部署编辑与保存仍使用既有版本校验。四种部署模式以及 AP 组、WLAN、MESH、LLDP 的实机组合验证待补。 |

本轮无线验证执行只读 API 请求。
