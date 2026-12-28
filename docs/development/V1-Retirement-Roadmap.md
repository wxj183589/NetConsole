# V1 退役路线图

资料绝对路径：D:/study/NetConsole-Workspace/NetConsole/docs/development/V1-Retirement-Roadmap.md。

## 当前结论

V2 是唯一正式产品。V1 已按产品决策退出研发和生产使用范围，旧代码、原始数据和必要工具保留为只读历史资产。2026-12-29 06:37（UTC+8）在 ROG 本机只读检查时，未观测到可确认为 V1 正式运行的进程。Windows 服务和计划任务均无 NetConsole 匹配项。本机观察仅覆盖当时可见的进程、服务和调度记录。现场 V1 停用、末次采集和数据库写入仍待核验。V2 的独立生产能力按 [接管矩阵](V1-V2-Feature-Mapping.md) 和 [P0 缺口](V2-Takeover-Gaps.md) 验收，Windows、真实设备和长稳仍待完成。

## 阶段路线

### R0：基线和保全（已启动，未完成）

- 固定 V2 基线、V1 冻结源码版本标记、待核实的现场部署版本及三个数据根用途。
- 建立功能矩阵、缺口清单和数据保全计划。
- 记录 V1 原始日志、数据库、工具和版本证据。
- 当前仅有 V1 冻结源码与版本标记、开发根一级元数据观察；没有数据库/原始日志/工具实物清单或恢复演练证据，生产根未访问。
- 退出条件：保全清单可复核，V1 数据未被修改。

### R1：P0 原生接管（进行中）

- 完成四库、整数身份和统一采集引擎的正式调用链。
- 完成 AC/FIT-AP、交换机/LLDP、轨旁 AP、Syslog、Quick Ping、Heartbeat、MESH、MR、History/Raw、设备管理和导出。
- 完成无人值守的启动、停止、排空、归档、恢复和父子任务生命周期。
- Ground 正式入口已接通 AC 和 MR 保存计划与冷恢复。F124（`5afe76ecb`）接通交换机 LLDP 与端口单独运行及与 MR、Heartbeat 混合运行，定向用例覆盖原 Raw 回读与按原 SSH 句柄确认排空。交换机选择仅限本次启动。冷恢复、真实设备、Electron GUI、全来源闭环和长稳验收继续按 [接管矩阵](V1-V2-Feature-Mapping.md) 跟踪。
- c4da08c7 检查点包含 B075 Heartbeat Current consumer、E081 Native Vehicle History（含 MR Channel Busy History）、D078 CSV 续导、D080 org_id 事务读回校验、B076 Quick Ping Raw 保存入口及 B077 Quick Ping checkpoint 恢复校验。A079 MR/MESH recovery 的两个提交已按等价 patch-id 确认进入主线：dcfbf6f2e 对应 f61adf6bb，b5babffbb 对应 97bb4a683；runtime admission 启动调用和主线测试均已核实，旧任务分支定向测试曾记 48 passed，本轮未重跑。C072 是 FIT-AP 光衰续导 Current 校验，不是 12-column resume fix；源 c47b96709 与主线 a0551e19d patch-id 一致（另有等价提交 65d452788），C 线在 c4da08c7 上报告相关两套定向测试 42 passed、1 warning。P0-17 predicate、P0-19 工程属性显式清除语义、resident Heartbeat plan/scheduler lease 恢复、P0-18 MR Current 来源、现场 CSV 分布/权限和 V1 历史批量导入（暂缓）仍待处理。
- 退出条件：每项成熟业务达到源码闭环、定向测试和正式入口，并记录仍待环境验收的边界。

### R2：产品和环境替代

- V2 默认 Electron 和正式 Windows 包的源码入口均进入 [V2 Product launcher](../../apps/desktop_electron/src/main/v2-product-entry.ts)。正式包调用包内 [V2 Backend child](../../src/netconsole/backend/v2_persistent_product_child.py)，通过 V2 持久 Catalog 建立独立 API。已核对的启动链未发现 V1 运行依赖。无 V1 安装环境的 Windows 产品实机仍待验收。
- 通用旧 Backend 入口仍可调用 Legacy MESH 服务，作为剩余旧入口继续退役。保留必要的历史读取和转换能力。
- Electron 正式入口覆盖成熟业务。
- Windows Portable/NSIS、首次安装、覆盖升级、卸载和用户数据保护通过。
- 真实 AC、FIT-AP、交换机、LLDP、轨旁 AP、光衰、MR、Syslog 和监测数据验证通过。
- 退出条件：现场操作不再需要启动 V1 后端、旧数据库或旧运行时。

### R3：稳定性和恢复

- 完成网络中断、设备超时、数据库锁、异常退出、系统重启、磁盘不足、任务取消和停止归档恢复。
- 完成 72 小时及必要的更长时间无人值守和历史查询长稳。
- 退出条件：数据完整性、任务一致性、资源释放和历史可追溯性达到项目验收标准。

### R4：现场停用核验和历史归档

- 发布 V2 现场操作和恢复手册。
- 以 V2 作为唯一日常业务入口。
- V1 进入只读归档状态，仅用于历史解释、恢复演练和受控数据读取。
- 退出条件：留下现场停用和末次采集、写入的记录，核验 V2 独立运行及隔离归档恢复。

### R5：退役后整理

- 在确认无调用者、无数据依赖、历史数据可访问和恢复演练通过后，审查 V1 旧代码和兼容层的删除范围。
- V1 仓库、历史提交、原始数据和必要工具继续按保全策略保存。
- 任何删除逐项记录依据、替代调用链、回归结果和恢复位置。

## 退役门槛

以下条件用于确认 V2 独立生产、现场停用和历史资产保全：

1. 需要保留的 V1 成熟业务全部由 V2 原生架构接管。
2. V2 正式运行不依赖 V1 后端、旧数据库或旧运行时。
3. 重要历史数据和原始证据可继续访问。
4. Windows GUI、安装升级和用户数据保护通过。
5. 真实设备和真实数据验证通过。
6. 无人值守长稳、停止、归档和恢复通过。
7. V1 稳定版本和数据可以在隔离环境恢复。
8. 现场业务具备只使用 V2 的操作条件。

## 当前未达到的门槛

- Timeline、车辆管理和车辆通信质量仍需完整产品闭环。
- 多源历史统一回放和全业务 Raw/History 消费者仍需继续核验。
- Windows 实机、真实设备、安装升级和长稳尚未完成正式验收。
- V1 历史数据导入尚未执行，未来导入接口和来源身份能力保留。
- V1 代码的独立仓库与维护分支未在 Workspace 内发现；稳定发布版本和现场部署版本仍未核实。
- MR、Syslog、MESH、Heartbeat、Timeline、数据库和现场工具资产仍没有实物清单、校验和及恢复演练记录。V1 数据根保持只读，不递归扫描、复制或迁移。

## 回退与证据

按 [数据保全计划](V1-Data-Preservation-Plan.md) 保留历史代码、原始数据和必要工具。当前尚无经核验的数据资产清单、校验和或恢复演练证据。出现 V2 数据完整性、现场兼容或恢复问题时，应由获授权保全流程基于届时完成并审核的清单进行隔离恢复，不通过覆盖 V2 数据库来回退。
