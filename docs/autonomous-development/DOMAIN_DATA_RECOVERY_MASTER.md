# NetConsole 1.5.24 全局业务数据恢复总表

## 2026-12-09 收尾结论

九站正式启用及离线恢复门禁 PASS，历史资料例外逐项保留。宁波 6 规范档案已建成两个原文索引并经安装版双分辨率回放。现场实机验证统一登记为 DEFERRED_NO_FIELD_ENVIRONMENT。具体证据见 [最终验收](TASK01_FINAL_ACCEPTANCE.md)。以下为各阶段历史记录。

## 2026-12-09 正式注册与设备读回

正式注册已从两站增至九站，七个新增局点均已实际撤回、恢复原注册表摘要并重新启用。安装版已在正式根逐站切换、读回设备并恢复原活动站杭州 9。宁波 12 两份空 diff 已纳入正式清单，68 份历史附件仍缺依据。九局点总体验收 PARTIAL，未完成的现场采集与历史身份映射详见逐站报告。运行证据为 Workspace `test-data/NetConsole/_runs/domain-recovery-1524/` 下的 `formal-installed-five-sites.json`、`formal-installed-three-ningbo-sites.json` 和 `formal-installed-ningbo12.json`。以下各阶段记录按当时的核验范围保留。

2026-12-09，总体 **PARTIAL**。正式安装指针指向 `D:\NetConsoleData-124`。版本保持 1.5.24。正式注册表只读复核为 9 站，含宁波 12。九站均有安装版隔离启动和重启证据。两项正式增量共 57 行业务事实，原有两份备份保留。每次写入前分别做了单库 SQLite Backup API 备份和隔离回灌，逐项收据登记来源、前后摘要和校验结果。

| 任务 | 来源与范围 | 正式恢复前 → 后 | 冲突、跳过和门禁 | 状态 |
| --- | --- | --- | --- | --- |
| S0 存储 | Workspace、六个重点目录、发布和工作树 | 历史清理 0 文件、0 字节。本轮回收与保留逐批记录，含杭州隔离安装切片和绍兴演练副本 | 旧回滚库 1 个含非空 WAL，两项低空间条件均触发。ZIP、SQLite 和表格重复量见存储专项 | PARTIAL，全量重建停建 |
| P0 设备和 FIT-AP | 正式两站、原备份及开发事实 | 杭 9 设备 117、AP 189；杭 10 设备 76、AP 948；本轮新增 0 | 杭 10 的 273 条接口分属 39 台旧 UUID，与当前库存无精确 MAC 或序列号匹配 | PARTIAL |
| P1 AP 身份查询 | Core 共享身份快照、LLDP revision | 业务库新增 0；已修复 LLDP 变化后的缓存刷新 | 定向回归通过；源码尚未作为新版安装到现场 | PASS（源码定向） |
| P2 LLDP | 两站正式邻居及备份 | 当前交换机邻居分别 251、1,026；新增 0 | 杭 10 的 10 项差异缺 Chassis ID，历史保留范围须区分 | PARTIAL |
| P3 双侧光衰 | 两份 A 级备份、正式端点历史、指定 Excel | 杭 10 异常事件 129 → 131 | 37 条备份独有事件中恢复 2 条，余 35 条。Excel 966 行中 659 行能解析 AP，缺可靠双侧独立时标 | PARTIAL |
| P4 工程归属 | DEV 杭 9 设计来源、正式节点 | 杭 9 工程及历史名称 0 → 55，二次比对无待插入 | 杭 10 成套设计来源和其他局点启用待核验 | PARTIAL |
| P5 地面无人值守 | 杭 9 正式历史、杭 10 两份原备份及在用新结构 | 杭 9 正式 3 次运行、3 个 READY 包；杭 10 的 6 次原运行新增 0 | 杭 10 源 42 个端点 UUID 均无法与目标解析，来源序列号及 MAC 也未提供唯一匹配；DEV、九站候选、杭州候选与两站部署 staging 的杭 10 地面库均无运行 | PARTIAL |
| P6 车载 MR | AC 原文和历史解析库、既有逐项清单 | 杭 9 / 杭 10 分别 74 / 4,395 个已有历史采集会话；新增独立车载会话 0 | 杭 10 两个会话仅有结构化观测，独立车载原始会话缺件；现场实时采集未验 | PARTIAL |
| DB 查询与完整性 | 正式根递归初检、两站局部写后对账及隔离查询计划 | 173 库 integrity / FK 初检通过；两次正式事务后受影响库再次通过。源码新增快照索引 1 个 | 安装版正式百万行库的索引维护及写入负载未验 | PARTIAL |
| GUI 双分辨率 | 正式安装与源码启动入口、既有验收证据 | 本轮正式 GUI 写入 0 | 关闭采集仅保障 Ground 仓储的一部分，启动链仍可恢复任务、迁移或更新正式库 | BLOCKED |

## 分站恢复与来源

**杭州 9。** 117 台设备、189 个 FIT-AP、30 个组织节点。按稳定节点 ID、类型、代码和正式名称匹配，正式恢复 55 条工程及历史名称。104 张表逐表对账，仅名称表改变。三个地面归档包 SHA-256、清单摘要及 ZIP CRC 通过。工作区收据为 `reports/maintenance/v124-hz9-node-alias-ad99f86c/receipt.json`。

**杭州 10。** 76 台设备、948 个 FIT-AP。按 AP UUID、MAC、序列号和正式采样时标验证后补入 2 条 AP 侧异常事件。98 张表对账仅涉及事件、业务版本和自增序号。未能确认身份或时标的记录继续保留在原件中。工作区收据为 `reports/maintenance/v124-hz10-ap-events-1aeea699/receipt.json`。

**绍兴 1。** 正式登记 2→3、撤回 3→2、再登记 2→3，撤回期间原 Registry SHA-256 一致。正式只读核验 34 个文件、12 个 SQLite 库及 3 个 ZIP，设备数为 0。安装版两次重启证据覆盖隔离根。 [绍兴恢复报告](DOMAIN_RECOVERY_SITE_SXL1.md)

**另外六站。** 杭州 4 信号 A/B 网、宁波 1/6/10 已完成正式注册、撤回、再注册及独立只读复核。宁波 12 在正式根完成安装版切站及独立重启，两次均读回 100 台设备、8 个 MESH 会话、36 个 MESH 档案，最终切回杭州 9。宁波 6 有四条 MESH 原文待核验。宁波 12 有两条空 diff 已在隔离区重建及校验，另有 68 条历史附件待核验。[其他局点报告](DOMAIN_RECOVERY_OTHER_SITES.md)

## 验证与交接

- [TASK-01 最终验收](TASK01_FINAL_ACCEPTANCE.md)
- [存储实测与可回收量](STORAGE_GOVERNANCE.md) · [长期目录与预算](../development/workspace-layout.md)
- [设备、身份缓存、LLDP、光衰和工程恢复明细](DOMAIN_RECOVERY_P0_P4.md) · [共享缓存既有性能测量](DATABASE_QUERY_PERFORMANCE.md)
- [地面无人值守与车载 MR 核对](DOMAIN_RECOVERY_GROUND_MR.md) · [正式库完整性及查询计划](DOMAIN_RECOVERY_INTEGRITY.md)
- [Electron 两档验收范围和阻断点](DOMAIN_RECOVERY_ELECTRON.md)

正式数据的恢复凭据仅保存在受控 Workspace。正式全量上线和现场采集验收均待满足对应门禁。PRODUCTION_DATA_MODIFIED=1，DATABASES_REMOVED=0。

## TASK-02 存储收尾

泉漳确认隔离运行根已回收 4 个文件，实际分配容量 67,829,912 字节。杭州工作台 45 份验收材料已按原摘要迁入合规报告目录。正式回滚收据继续保留，D 盘仍低于大型全量作业门槛。[存储实测](STORAGE_GOVERNANCE.md)
