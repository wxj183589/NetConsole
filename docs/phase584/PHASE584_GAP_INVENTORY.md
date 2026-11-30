# Phase 5.8.4 缺口盘点

核对本地及远端 `main` 为 `480fa720`，DevStatus 为 `c07b8cc`。历史证据来自 Phase 5.8.1 交付、Phase 5.8.2 产品报告和 Phase 5.8.3 DevStatus 验收。

| 模块 | 基线状态 | 缺失证据或实现 |
| --- | --- | --- |
| 设备档案 | PASS（历史 API） | AC、SW、FIT-AP 配置快照、差异、ZIP 已通过。本轮关注桌面操作和交叉链接 |
| 设备任务 | PARTIAL | 配置采集、部分成功、重试及导出有证据。待审阅配置生成与实机下发是独立入口 |
| 无线迁移 | BLOCKED | 已知实验清单只有一台 AC，需第二台控制器和迁移前后证据 |
| 本地文件与远端文件 | PARTIAL | AC、SW 已实测 SFTP。FIT-AP 已确认 Telnet 和文件目录，待独立文件协议与认证证据 |
| 轨旁 AP | PARTIAL | 保留自动归属及有效变化历史。缺少可控的现场异常与恢复链路 |
| Ground | PARTIAL | HZL9、HZL10 历史分页与原始导出已有证据。需要核对活动 Run 分离和大样本查询 |
| 控制台 | PARTIAL | 取消和宏有自动化覆盖。多窗口端到端交互仍待补验 |
| 页面加载 | PARTIAL | 已有共享导航反馈和档案列表加载器。需要继续检查过期响应、页面生命周期和故障恢复 |
| COM | DEFERRED | 按本阶段要求延期 |
| Workspace | PASS | 布局检查通过，阶段工作树已登记 |

复用 Phase 5.8.2 的十个开源项目对照。本轮沿用 NetBox 的设备档案职责、eNMS 的设备任务及单设备结果拆分、LibreNMS 对观测及历史状态的区分。[开源研究矩阵](../phase582/OPEN_SOURCE_PROJECT_MATRIX.md)

## 源码映射

| 页面组 | 后端与存储入口 | 本轮验收深度 |
| --- | --- | --- |
| 工作台、设备、档案、控制台 | 设备与操作路由、Terminal 路由、Device/Fact/ConfigSnapshot repositories | 入口巡检。档案补 UUID、权限失败、重试；控制台多窗口待完整联测 |
| AC、FIT-AP、无线看板 | AC 入口、Wireless Dashboard 路由、AC 与 AP Identity repositories | 入口巡检和聚合轮询对比。双 AC 和 FIT-AP 文件协议仍有外部阻断 |
| 组织、基础资料、轨旁 AP | Rail Infrastructure、Rail Relationship、Base Data 和 Trackside AP 路由 | 入口巡检；现场异常至恢复需独立 DOM 采集 |
| Ground、MESH、车载 MR | Ground、MESH、Online MR 路由及各业务 repository | 实时与回放入口；补 Ground 指定 Run 的 MESH 解析与原文大样本。现场长稳与 MR 全链路待验 |
| 任务、配置中心与设备文件 | Task、Device Operations、File Management 与 Terminal 路由 | 产品 API 真机采集与 SFTP 只读目录。预览、下发和回滚仍待闭环 |
| 工具、网络服务、设置、日志 | Network Tools、Local Network Services、System 和 Site Storage 路由 | 入口巡检；逐工具业务压测与异常交互另需证据 |

页面来源为 `apps/desktop_renderer/src/router/routes.ts` 和实际 Vue Router 注册表。API 来源为 `src/netconsole/backend/api`，持久层入口为 `src/netconsole/repositories`。完整路由、重定向和导航采样随 Electron 证据保存在 Workspace；参数页单列。
