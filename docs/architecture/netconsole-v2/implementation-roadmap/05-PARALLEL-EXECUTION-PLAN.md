# 05 并发研发执行计划（通道、所有权与批次）

依据：04 文档 DAG + 仓库执行台账既有分工（A 采集/Syslog、B 轨旁、C 基础回传、
D QuickPing/Heartbeat/无人值守、E 历史回放、F 退役精简、W 原生门禁；动态池 4~6、
单文件单责任人）。本计划与台账对齐，把任务书的 A~G 通道映射如下，
**不新造与台账冲突的编号**：

| 本计划通道 | 台账分工 | 边界（业务） | 代码所有权（独占目录/文件） | 禁改（他人所有） |
|---|---|---|---|---|
| **A 统一采集接管** | A + D 的装配部分 | COL-01/02/07/10/11 装配、Syslog 正式接管、资源指标接口 | `core/v2_collection_engine.py`、`core/v2_collection_resources.py`、`application/rail_transit/v2_ground_wiring.py`、`backend/electron_integer_syslog.py`、`storage/v2_collection_file_raw.py`（与 D 共享→A 为唯一所有者，D 只调用） | `repositories/v2_integer_foundation.py`（C） |
| **B 轨旁/FIT-AP/光衰** | B | BIZ-03/04、COL-04、XCH-05 规则复用 | `services/rail_transit/trackside_*`、`adapters/trackside_switch.py`、`repositories/trackside_switch_publication.py`、`services/trackside_ap_*` | `TracksideApBusinessView.vue` 的**列定义与导出字段**（冻结，只许回归测试扩展） |
| **C 数据底座与轻量包** | C | DAT-01/02/03/04/07/08/10、XCH-01~04/06~10 | `repositories/v2_integer_foundation.py`、`repositories/v2_persistent_catalog*.py`、`backend/v2_persistent_catalog*.py`、`services/site_package_staging.py`、`config/storage_registry.yaml`（Schema 唯一所有者） | 任何通道不得直改四库 Schema；变更走 T02 契约评审 |
| **D 常驻任务与无人值守（台账 D）** | D | COL-05/06/12、RUN-06/07 装配侧 | `backend/electron_integer_quick_ping.py`、`backend/electron_integer_heartbeat.py`、`storage/v2_integer_*.py`、`services/ground_unattended/{quick_ping,heartbeat_supervisor,supervisor}.py` 的**接管适配点**（新文件优先，改老文件须 A 会签） | `services/job_center/*`（归 G 的任务适配层，D 只调用其登记 API） |
| **E 历史/回放/质量证据** | E | DAT-04 投影、BIZ-06/07/08/10/11、COL-08/09 | `services/ground_unattended/history_v2_*.py`、`raw_query.py`（只读扩展）、`components/ground-unattended/*`（组件层，不动页面路由） | `repositories/ground_unattended_repository.py` 的写路径（归 A/D） |
| **F 性能/退役治理** | F | PERF-01~06、COL-10 账本、C15 逐模块退役、代码规模口径 | `scripts/architecture/*`、`scripts/quality/*`、E 系列基线脚本、legacy handler 拆分（`services/job_center/handlers/legacy_tasks.py` 逐函数下沉） | 生产 Schema、正式页面 |
| **G 诊断与专项报告（后段）** | 并入台账 D/F 的收尾段 | PERF-07/08 呈现、RUN-07 四级进度适配层、BIZ-12 报告引擎 | `services/job_center/task_application_service.py`（适配层）、`views/system/*` 诊断区、`services/*report*` 新引擎目录 | 报告数值口径（归 E 的模型定义） |
| **W 制品与验收门禁** | W | RUN-10、PERF-09/10/12、PC-30/31/32 | `apps/desktop_electron/scripts/package*.mjs`、installer、`apps/desktop_electron/src/main/portable-data-root.ts` | 业务代码（只验收、只打制品） |

## 1. 共享接口清单（必须先冻结、再并行）

| 接口 | 内容 | 冻结任务 | 消费者 |
|---|---|---|---|
| IF-1 观测键与收据 | `ObservationKey/StreamKey/RawObject` + `FileReceiptSink` 语义（B01 已冻 v1） | T02（复核 B01，不重写） | A/D/E |
| IF-2 代次发布 | publication 代次校验模式（含 AC/FIT-AP 扩面清单） | T02，B 通道提供轨旁现行实现为范本（`database.py:546-595`） | A/B |
| IF-3 指标 DTO | CPU/RSS/待写字节/写入延迟/连接数/队列深度（`ResourceSample` 已有时形） | T02（D 在 T04 前冻结数值口径） | A/D/G |
| IF-4 四级进度 | 采集/落地/解析/业务 四态字段与终态枚举 | T09 设计、T02 批准 | D/G/E |
| IF-5 身份映射对账报告 | 来源映射表结构与冲突码（XCH-04） | T12 首交付 | C/B |
| IF-6 时间契约 | 局点时区存储与六时间语义字段（D04：规范已定方向，T02 技术冻结） | T01→T02 | A/E/B |
| IF-7 投影/缺口语义 | GAP/UNKNOWN/STALE 与真实零值区分（回放与报告共用） | T10 设计 | E/G |

## 2. 批次安排（与 07 路线图对应）

**第 0 批（串行，全部通道的准入）**：T00 基线同步 → T01 决策冻结 → T02 契约冻结。
验收前任何通道不得以「先写代码后对契约」方式开工；本批完成标志是 08 文档
决策项全部有签收结论（或显式延期+降级验收方式）。

**第 1 批 P0（接口冻结后并行，动态池 4~6）**：
- A：T04 Syslog 正式接管（PC-10 双协议）。
- D：T05 QuickPing 正式桥、T06 Heartbeat 正式接管（两任务可由 D 通道内串行、
  与 A 并行；若人力允许拆两执行单元，但共用 `v2_ground_wiring` 文件时须单所有者排队）。
- B：T07 轨旁受信 Raw 接入登记 Worker（只在发布层动刀，页面零改动）。
- C：T03 整数底座正式入口（enrollment 工具 + packaged 可达性，依赖 D01）。
- E：T10 历史维度投影设计+合成数据实现（真实数据版等各源接管后补验）。
- W：T19 并行启动隔离应用身份与构建准备（台账口径「立即并行」，实际制品过 RC 门）。

**第 2 批（承接批）**：T08 无人值守统一停机（A/D）→ T09 任务登记四级进度（G）；
T12 轻量包升级（C）→ T13 整站复制（C）；T11 MR/MESH 证据轴（E）；
T14 接入区间/运行片段模型（E，合同先行）；T17 诊断中心（G，指标来自 A）；
T20 归档压缩保留执行（A/F）。

**第 3 批（数据条件批）**：T15 车辆质量模型（须 V2 现场样本积累，D10）、
T16 专项报告（模型类）、T18 低配长稳（须 T19 制品）、T21 逐模块退役收尾（F）。

## 3. 冲突与合并规则

1. 单文件单责任人：上表「所有权」列外人员改该文件须所有者评审；合并冲突以
   所有者版本为准，另一方以适配层方式接入。
2. Schema 集中管理：`v2_integer_foundation.py` 的 `_STORES` 与
   `storage_registry.yaml` 仅 C 通道修改，且必须同 PR 附迁移/回滚测试
   与 B01 契约版本递增说明。
3. 组合根 `backend/api/main.py` 归 A 所有（装配点），其他通道新增路由走各自
   `*_router.py` 并在 T02 预留挂载点，禁止向 `create_app` 堆业务分支。
4. 冻结面：轨旁 12 列与导出字段、RSSI 展示函数、Syslog 四类契约、
   QuickPing 主备分组语义——变更须带消费者回归（06 文档）。
5. 未执行/等待/阻塞任务不计入有效并发（台账口径）；每批结束按 06 矩阵
   逐任务登记证据等级，状态只许由证据升级，不许由提交存在升级。

## 4. 当前不应启动的事项

- T15/T16 模型类报告（无 V2 现场数据，启动即虚假达标）。
- PC-22 自动续补（BLOCKED，放行门未过，禁止以「先写自动逻辑」绕过）。
- V2 独立安装包宣传性交付（D01 未决前，制品仅供内部验收）。
- CH15 的 UI 工作台新建（模型未冻前只许后端合同+合成数据，不得先做页面）。
- 任何以 TEST 运行时冒充正式默认切换的「接管 PR」。

---

## 附录（第四轮补）：所有权与执行位置细化

原文通道表未覆盖三类文件，现补唯一所有者（代码证据为文件清单本身）：

| 文件/目录 | 唯一所有者 | 说明 |
|---|---|---|
| `apps/desktop_electron/src/main/{entry,index,backend-manager,ipc}.ts`、`src/preload/*`、`src/shared/bridge.ts` | W | 正式入口与 IPC 契约；C 通道的启动模块（`scripts/persistent-catalog-*.mjs`）以被调用方出现，禁止 C 直改 main |
| `apps/desktop_renderer/src/views/rail-transit/{GroundUnattendedView,QuickPingPage,HeartbeatPage,SyslogPage,GroundHistoryPlayback 蒙版}.vue`（页面层） | D（页面装配）/ E（`components/ground-unattended/*` 组件层） | 页面与组件分层所有权；轨旁页 `TracksideApBusinessView.vue` 列定义冻结归 B |
| `src/netconsole/core/database.py`（Legacy 主库 Schema） | B（轨旁 publication 段）+ C（整数域登记）双签 | 两通道同改一文件时以「段所有者+注册者」双评审；整数 `_STORES` 仍只归 C |
| `services/ground_unattended/raw_query.py` | E | 历史/投影读路径；A/D 需改须 E 评审（D 的 device_time 投影在 `application_service.py`，不在此文件） |
| `services/job_center/handlers/legacy_tasks.py` 拆分 | F 拆分、B/D/G 按域认领函数 | 拆分前冻结 handler 对外签名（IF-8 补）；G 的 `task_application_service.py` 只经签名调用 |

**回退要求（新增准入项）**：每项接管任务（T03~T08/T12）合并时必须同带旧路径
回退开关与对账报告（feature_registry 或等价装配开关），缺回退不得合并；
T21 退役旧实现以回退验收通过为前提，与 C15「迁移决策不是切换授权」一致。

**执行位置**：云端 Agent 承担 T01/T02/T09/T14/T21 的设计、合同与 Linux 隔离
测试；T03/T04/T05/T06/T07/T08/T13/T17/T18/T19 的验收层必须在本地
Windows 11 + 真实/回环设备执行（不使用 WSL2），云端结果只作预验证，
不得登记为正式验收（06 文档分层表）。
