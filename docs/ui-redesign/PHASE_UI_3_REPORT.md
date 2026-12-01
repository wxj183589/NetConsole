# Phase UI-3 AC 与 FIT-AP

状态 **PARTIAL**。AC 列表使用已有部署 API 和设备 UUID，新增可切换和关闭的控制器上下文右栏。设备档案和 FIT-AP 资源沿用既有路由和 Feature Gate。

| 验收项 | 状态 | 证据 |
| --- | --- | --- |
| AC 列表与右栏 | PASS | 真实 Electron 从隔离验收副本读取 3 台控制器，切换两台对象并关闭面板。1920×1080 和 2560×1440 截图见 Workspace `reports/tests/ui-3`。 |
| AC 到 FIT-AP | PASS | 控制器右栏跳转保留 AC UUID，资源页读到 AP 记录，详情右栏显示序列号。 |
| 定向回归 | PASS | Renderer 37 项、Python 32 项，Renderer TypeScript 与构建通过。 |
| 四种部署模式 | PASS | Electron 会话通过原有带版本校验的部署 API 依次保存和读回独立、堆叠、集群、1+1，并恢复验收副本原分组。 |
| 无线组合验证 | PARTIAL | 最终集成版通过 Electron API 读取 189 台 FIT-AP，均有关联交换机，详情的 AP 组字段均为空。抽查 10 台均包含序列号和射频。一个对象读取当前 LLDP 行。非空 AP 组与现场 WLAN/MESH 组合待验。 |

部署验证写入仅发生在隔离验收副本。其余无线验证执行只读 API 请求。
