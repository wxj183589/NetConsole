# NC-V2-INTEGER-SCHEMA-REVIEW — AR-04 四库与整数身份逐表评审

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。逐表数据见 `NC-V2-SCHEMA-INVENTORY.csv`（SCH-01..25）。全仓 SQL 文件为 0——schema 全部位于 Python DDL 字符串（`database.py` 78 表/94 索引、ground 仓储 42 表/50 索引、foundation 22 表/2 索引、history_store 18 段/8 索引、task_repository 8 表/8 索引、shadow 14 表/0 索引），评审须以 DDL 串为唯一事实源。

## 一、V2 候选四库（foundation）逐域结论

**Static（SCH-01..09，形态正确）**：organizations/devices/management_addresses/ports/fit_ap_ac/rail_segments/fit_ap_segments/vehicles/syslog_settings/sources/source_generations/source_device_bindings 全部 INTEGER PK + CHECK/FK 完整，设备静态属性不向高频表复制（地址独立成表、组织以 FK 引用而非名称冗余）。此域可直接升格为正式 Static（TASK-10），仅需补：目录 keyset 分页索引核对（已有游标形态）、唯一约束清单显式化。

**Dynamic（SCH-10）**：`device_state` 仅设备状态、无名称/IP 冗余，形态正确；欠缺状态查询索引与写入节流策略（与 TASK-04 台账批同期）。

**Tasks（SCH-11/12）**：`tasks`/`sessions` INTEGER PK 形态正确，但与正式 `task_snapshots`（TEXT PK + result_json 大列，SCH-18）语义未对齐——正式任务域的事件写放大（NC-AUD-021）与逐行解压（NC-AUD-022）问题在 TEST 形态中不可见。建议：以 foundation 的 tasks/sessions 为目标形态，正式域按 TASK-06/07 改造后切换，禁止双形态长期共存。

**History（SCH-13..15）**：`device_events` 为 TEST 小表非正式设计；`quick_ping_test_samples_v1`（CHECK 1..8）与 `heartbeat_test_facts_v1`（1..128、0..2、1000ms、deadline 恒定）为夹具上限入 schema（NC-AUD-005)。正式 History 表须新建（见 HISTORY-SCALE-DESIGN），两张 _test 表随 schema v4 移除并以参数化夹具替代（TR-16）。

## 二、正式库逐表风险（与迁移目标对照）

- **TEXT UUID 业务关联面**：`devices` 的 `device_uuid` TEXT 唯一键被几十张表以 `NOT NULL` + `REFERENCES devices(device_uuid)` 锚定（SCH-16/17）；ground 42 表多数 TEXT PK 与 UUID 锚（SCH-21/22）；tasks 三表 TEXT PK（SCH-18..20）。整数化需逐表切换外键类型——该工作量与 TASK-10 同批，禁止产生「整数+UUID 双列」过渡列（既定禁双写）。
- **高频表冗余**：ground 事件表以文本标识设备/运行（SCH-21），写入即复制身份文本；正式 History 须以整数 FK + 时间序（SCH-24 形态为正确方向，但其 BLOB 主键+整数实体尚未与正式设备域打通）。
- **大 JSON/大列**：`task_snapshots.result_json`（SCH-18）与 `history_events_v2.payload BLOB`（SCH-24）为两类大列；前者应随 TASK-07 退役旧路而收敛为摘要+blob 引用，后者保留但须有大小上限与溢出文件策略（当前无，见数据安全专项 ZIP 上限同源问题）。
- **索引密度**：`database.py` 94 索引/78 表（约 1.2/表）量级正常，无写入放大极端值；foundation 仅 2 索引/22 表，升格时须按查询模式补齐（目录、状态、时间序），禁止预建无用索引。
- **site_id 重复存储**：TEST foundation 以局点独立一库实现隔离、不在高频表存 site_id（正确）；正式 ground 表以 site_id 列参与索引键属多局点同库历史形态，新库形态不继承。

## 三、跨库一致性（SQLite 不支持跨库外键——实际保障方式）

明确：SQLite 无跨数据库外键约束，任何「DB 自动保证跨库一致」的表述均不成立。实际保障三层：

1. **同局点内应用层契约**：Static 为身份权威，Dynamic/History 以整数 FK 引用；写入方（采集链）先在 Static 校验代次（source_generations 形态已存在），失败则不写事实并记结构化拒绝计数。
2. **回执同事务**：Raw 与 Facts 回执同事务（整数链 PC-10/11 已验形态）；跨库（Static→History）以「本地事务 + outbox」衔接，outbox 抽取将源事件物化并裁剪（history_store 既有形态，保留并审计其幂等键）。
3. **对账探针**：整站复制/轻量包导入后跑注册表-文件-行数三方对账（NC-AUD-052 验收件），不一致即暂停而非自动修复（与 PC-22 结构暂停口径一致）。

## 四、逐条身份解析审计结论

正式链存在逐条跨库身份解析的热点两处：任务列表逐行查结果（NC-AUD-022，非身份解析但同属 N+1 型）与 ground 历史以文本标识逐条对齐（NC-AUD-041）。Static 域本身（foundation）无逐条解析——目录分页一次取齐。结论：问题不在目标形态，在未切换的正式三代/UUID 域；TASK-10/15/17 关闭之。

## 五、正式 schema 差异建议（优先级）

| 优先级 | 差异 | 依据 |
|---|---|---|
| P0（RC1 前） | History 去 TEST 上限 CHECK（SCH-14/15）；Static 升格整数主键（SCH-16 域切换） | NC-AUD-005/003 |
| P1（RC1–RC2） | Tasks 域事件批量化 schema 面（SCH-18/20：状态列窄化、result_json 退役到 blob 引用） | NC-AUD-021/022 |
| P1 | ground 事件表 julianday 排序消灭（表达式排序→ts 直排或表达式索引，SCH-21） | NC-AUD-029 |
| P2 | History 一代合并（SCH-23/24，旧代只读冻结） | NC-AUD-041 |
| P2 | 大列上限与溢出策略（SCH-24 payload） | 本节三 |
| P3 | 索引补齐核对（foundation 2→按查询模式） | 本节二 |

不新建第三套四库实现：升格 foundation 为唯一正式候选，shadow（PR-15）定性后退役或降级为测试夹具。
