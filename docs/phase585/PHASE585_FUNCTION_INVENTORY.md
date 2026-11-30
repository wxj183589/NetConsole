# Phase 5.8.5 功能盘点

开工核对产品两侧 main 为 `4cb1a8ca`，DevStatus 两侧为 `ac2bc23d`。本轮依据 Vue 路由、API 和历史验收定位真实缺口。历史依据涵盖 DevStatus 的 Phase 5.8.1、5.8.3、5.8.4 报告及 [Phase 5.8.2](../phase582/FINAL_ACCEPTANCE_REPORT.md)。

| 优先级 | 模块与入口 | 服务、持久化和主要风险 | 开工状态 |
| --- | --- | --- | --- |
| P0 | 设备管理、UUID 档案七个分区 | Device、Device Fact、Snapshot repositories；台账、现场观测与工程资料各有来源 | PARTIAL，既有真机采集和归档证据 |
| P0 | 诊断、配置备份、配置生成、升级、其他任务 | Device Task Service 与 Job Center，当前局点的任务和结果按 UUID 关联 | PARTIAL，检查取消、能力匹配和只重试失败设备 |
| P0 | 配置采集中心与写入流程 | 按站点查询快照、差异、受控模板 | PARTIAL，配置写入、校验和回退单列 |
| P0 | 控制台、录制、快捷按钮 | Terminal transport、WebSocket、Batch Dispatcher、Electron 窗口与同步桥 | PARTIAL，既有回环双窗同步证据，检查确认后目标漂移 |
| P0 | Ground 实时与历史回放 | Ground Running Service、Raw spool、Run 仓库、历史查询与导出 | PARTIAL，检查 Quick Ping 稀疏游标及局部异常 |
| P1 | AC、FIT-AP、无线看板 | AC/FIT-AP repositories、H3C 命令和版本适配、工程状态投影 | PARTIAL，现场版本覆盖与历史回归分别记录 |
| P1 | 组织结构、基础资料、轨旁 AP | 局点工程资料和 AP Identity、光模块与有效变化历史 | PARTIAL，以已有历史与隔离数据核对 |
| P1 | MESH 分析、车载 MR 实时及回放 | MESH 与 Online MR 领域服务，实时状态和指定会话带独立键 | PARTIAL，大样本和持续运行待核对 |
| P1 | 文件管理、设备文件、诊断下载 | 受管目录、远端队列与原生另存工作流 | PARTIAL，检查目录失败与任务轮询恢复 |
| P1 | 网络服务及工具 | TCP/UDP、本机服务调度、端口回收及网络组件 | PARTIAL，隔离启动停止和退出回归 |
| P2 | 工作台、外部工具、日志、设置 | 工作区导航、System 与 Site Storage API，日志路径受对应根管理 | PARTIAL，三视口复验，按工作流记录 |
| P2 | 串口硬件 | COM 软件回归沿用 | DEFERRED |

按任务要求撤出三项范围，从当前 Backlog 和验收矩阵移除。历史报告作为原阶段快照保留。开源对标沿用 [Phase 5.8.2 源码和许可证矩阵](../phase582/OPEN_SOURCE_PROJECT_MATRIX.md) 以及 [Phase 5.8.4 固定版本参考](../phase584/PHASE584_IMPLEMENTATION_PROGRESS.md)。
