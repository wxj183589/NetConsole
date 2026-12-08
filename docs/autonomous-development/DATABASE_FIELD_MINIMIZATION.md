# 数据库字段审查

## P2 查询计划

在隔离设备库实际执行 SQLite `EXPLAIN QUERY PLAN`。设备 UUID 查询 LLDP current、按 UUID 与规范化本端口查询 LLDP current，以及按 UUID 与规范化端口查询光衰 current，基线均为表扫描。隔离试验加入两个以 UUID 开头的复合表达式索引后，三条查询均转为索引查找。局点故障分页、处理记录和 AP MAC 别名分别命中现有 `idx_lldp_incident_device`、`idx_lldp_incident_action` 和 `idx_ap_identity_mac_alias_lookup`。光衰当前值的入口读取 current 快照。样本为隔离 SQLite，计划结果不包含现场吞吐推断。

AP 精确 SN 的规范化比较使用局点索引先缩小候选。AP ID 和 AC 加原始名称使用同一批量精确接口，AC 归属保持控制器作用域。MR 运行会话使用现有会话主键及局点、更新时间索引。两条新索引的现场建索引成本和既有生产库升级仍需独立维护评估。本机证据位于 Workspace 内 `test-data/NetConsole/lldp-electron-20261208/sqlite-query-plans-before.json` 和 `sqlite-recovery-and-query-plans.json`。

每个迁移须随字段列出所属域、来源、写入者、消费者、保留期、持久化理由、可推导性和查询索引。以下为本轮已核实的决策。

| 数据 | 来源与写入者 | 消费者及生命周期 | 持久化与索引 |
| --- | --- | --- | --- |
| 无线光衰状态 | AP 诊断或交换机端口测量，各自的 Repository 事务 | 无线、轨旁报表和告警；每端点保留 current/previous，重启后恢复 | AP 与 SWITCH 侧、设备身份、端点身份及采集时间独立。相同值只更新时间，变化滚动双快照。旧 optical_history 保留但不再追加每次采样 |
| 心跳当前检查点 | 原始采样分段及状态机，由地面无人值守事务更新 | 恢复和当前视图，每个运行流和实体一条 | 按局点、流及实体主键覆盖；批次内保留最新顺序 |
| 原始日志索引 | Syslog 写入器注册分段与解析游标 | 原始回放与中断恢复，期限取局点配置 | 原文在分段文件，SQLite 保存定位和处理进度 |
| 工程属性 | 轨道工程归属或已发布的设计关联 | 组织、无线、设备读投影，按业务生命周期保留 | 稳定 ID 和审计是恢复依据，物理接入站独立推导 |

既有 JSON 快照属于既有恢复协议。本轮心跳查询优化没有新增列或索引。光衰当前值和上一次有效变化在 current 表内双快照维护。已有历史表只保留为兼容、核查和迁移依据，本轮不删除，也不再追加逐次采样流水。

AP 运行上下文的 MAC 别名、端口、接入站、设计点位和版本组成进程内读投影。它通过既有身份索引、LLDP、组织及设计关联读取，支持运行时重建。AC 详情按局点及 AC/AP 稳定 ID 缓存当前分页投影。

## 2026-12-08 九局点核心库清单

最终隔离候选九个核心库合计包含 102 种业务表，176 个显式或自动索引。同名表 DDL 和索引定义跨站一致。逐表列名、类型、默认值、主外键、索引、局点覆盖及源码读写位置见 [DATABASE_SCHEMA_INVENTORY.md](DATABASE_SCHEMA_INVENTORY.md)。静态语句检索未定位 29 张表的直接写入、18 张表的直接读取，其中含动态表名和历史兼容表。清单对这些条目逐项标识。

设备事实、FIT-AP资源、未认证 AP、车站在线汇总的近期变化由 core/storage/current_history_retention.py 的 MAX_RECENT_PER_RESOURCE 限定每资源 10 条；其 current 记录保留最新状态。光衰 current/previous 由侧别独立保存，既有光衰历史不受 Recent10 自动删除策略影响，本轮不新增采样历史、不裁剪旧记录。设计项目、版本和关联历史随工程业务保留。其他表缺少可核实的固定 TTL 时以实际删除、归档或维护入口为线索，本次未变更任何保留策略。

## 光衰双快照及旧历史保留

AP 和交换机每个独立端点在 SQLite 持久化 current 与 previous 快照。首次采样初始化 current，previous 为空；相同值仅推进成功采集时间；值变化时将旧 current 转入 previous。失败不覆盖有效快照，不推进成功采集时间。较旧采样不能覆盖较新 current。AP 身份与交换机端点身份和时间戳独立。

`optical_history` 和 `device_optical_modules_history` 中已存在的历史数据保留以供兼容、核查和迁移，本轮不删除或裁剪。现有采集写路径不再为相同采样或状态变化追加无界采样历史。任何历史归档或清理仍须独立审计和可恢复流程。HCL S6850 真实只读采集 55 个有效 RX，经隔离 SQLite 写入及独立 Python 进程读回 55/55，一致性、SQLite 完整性、外键与端点唯一性通过。

## LLDP 当前及上一次快照

`device_lldp_neighbors` 保留端口最后已知邻居快照、上次状态和当前存在标志。仅 `complete_snapshot=True` 的完整成功采集可确认邻居消失。确认消失时保留最后已知 System Name、Chassis ID、MAC、Port ID 和 `last_seen_at`，写入一条 `missing` 变化记录；持续消失仅推进 `last_poll_at`。邻居恢复写入 `recovered` 记录。采集失败、部分响应和普通空列表不标记消失。设备 LLDP UI 和事件处理闭环尚未进行 Electron 验收。

## 2026-12-08 LLDP 设备域的持久化事实

| 表 | 写入者与消费者 | 保存理由、生命周期及索引 |
| --- | --- | --- |
| device_lldp_chassis_bindings | 设备发现身份解析器写入，发现与身份回读使用 | 带类型的机箱标识与设备 UUID 的已知绑定。随设备档案保留，组合主键去重，重启可恢复。 |
| device_lldp_incidents | 设备发现事务记录消失和恢复，处理服务更新处置状态，详情页查询 | 每次消失独立登记。保存首次消失、物理恢复和当时邻居标识。局点、设备和事件 ID 支持分页，未恢复邻居唯一索引抑制重复事件。 |
| device_lldp_incident_actions | 处置服务追加，设备详情按事件读取 | 措施、关闭原因、提交时间及可核验的操作账号来源是审计事实。按事件 ID 和操作 ID 顺序查询，长期保留。 |

现有邻居表保存最后有效值、上一次不同快照、存在状态和采集时间。未知的历史操作人及消失时间保持未知。归档文件的 SQLite 索引在隔离 PoC 内评估，详见[原始证据归档方案](../investigations/RAW_EVIDENCE_ARCHIVE_POC.md)。
