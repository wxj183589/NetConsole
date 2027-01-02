# 轨旁 AP 主数据与关联模型

## 1. 权威边界

`/rail-transit/base-data` 的页面草稿是站点、设备站点绑定、区间、轨旁 AP、逐站规划和车载 MR 的唯一编辑聚合。`TracksideApPlanningTab.vue` 是受控双态组件，只接收 `modelValue / stations / editing / readonly / saving`：`editing=false` 时只渲染文本与状态标签，`editing=true` 时才发出草稿、校验和“从设备管理生成站点”意图；它不加载基线、不维护锁、不保存、不轮询任务。

站名、区间名和 VLAN 都是展示或业务属性，不能作为关系主键。正式 AP 规划由版本化设计模型负责：项目的 `published_version_id` 指向当前正式版本，版本中的设计点是正式数量和工程归属的事实源，实际 FIT-AP 只能通过 `rail_ap_design_association` 显式关联。没有正式 AP 设计项目的历史局点才使用 `ac_trackside_ap_plan(mode='unified')` 兼容规划；它不能与正式设计点叠加统计。

活动关系使用：

- `devices.station_id -> __base_station__.station_id`
- `ap_extension_points.station_id -> __base_station__.station_id`
- `ap_extension_points.section_id -> __base_section__.section_id`
- `rail_ap_design_project.published_version_id -> rail_ap_design_version.id`
- `rail_ap_design_point.version_id/point_id -> rail_ap_design_project.id`
- `rail_ap_design_association.point_id/version_id -> rail_ap_design_point`
- `ac_trackside_ap_plan.station_id -> __base_station__.station_id`（无正式设计时的历史兼容关系）

新站点 ID 从稳定 `node_uid` 生成；设备来源候选返回 `source_device_ids`。站点与区间子页可以创建站点并绑定设备；轨旁 AP 规划子页只能消费候选已匹配的正式 `station_id`，不能同时创建站点。站名修改只更新展示字段，不改变关系身份。

### 数据所有权矩阵

| 领域 | 事实来源 | 稳定关联键 | 只读/派生内容 |
| --- | --- | --- | --- |
| 受管设备 | `devices` | `device_uuid`、`station_id` | 设备站名是兼容展示值 |
| 正式站点/区间 | `ap_extension_points` 的基础记录 | `station_id`、`section_id` | 名称、顺序、里程等属性 |
| FIT-AP 运行资源 | AC 采集表 | AP UUID、规范 MAC/Radio/BSSID | 在线状态、AC 名称、光功率 |
| 轨旁 AP 扩展资料 | `ap_extension_points` 的 AP 记录 | 记录 ID、基础 MAC、`station_id`、`section_id` | FIT-AP/LLDP 运行字段只拼接展示 |
| 正式 AP 规划 | `rail_ap_design_project` 的已发布版本和设计点 | 项目 ID、版本 ID、设计点稳定 ID | 草稿、发布边界和关联历史 |
| 实际 FIT-AP 关联 | `rail_ap_design_association` | 设计点 ID、实际 AP UUID | 活动、待复核、解除和替换状态 |
| 历史兼容规划 | `ac_trackside_ap_plan(mode='unified')`（无正式设计时） | `station_id` | VLAN、备注和站名快照；旧 AP 数量不进入正式设计统计 |
| LLDP | `device_lldp_neighbors` 及历史表 | `device_uuid`、接口、完整邻居 MAC | 只提供拓扑证据和站点建议 |
| AP Identity | Identity 实体、alias 与索引状态 | Identity entity ID、完整 MAC alias | 聚合 AC 与扩展资料，不成为第二套 AP 主表 |
| 轨旁 AP 业务 | 无独立事实表 | 上述稳定 ID 的只读组合 | 在线、规划、光衰和一致性状态 |

```mermaid
flowchart LR
    D["设备 devices\ndevice_uuid / station_id"] --> S["正式站点\nstation_id"]
    S --> P["正式 AP 规划\n已发布版本 / 设计点"]
    P --> V["实际关联\n设计点 / FIT-AP UUID"]
    S --> LP["历史兼容规划\n无正式设计时"]
    S --> E["轨旁 AP 扩展\nstation_id / section_id"]
    A["AC / FIT-AP\nAP UUID / MAC / Radio / BSSID"] --> I["AP Identity\nentity_id / exact aliases"]
    E --> I
    D --> L["LLDP 观测\ndevice_uuid / interface / neighbor MAC"]
    L --> I
    P --> B["轨旁 AP 业务\n只读派生视图"]
    I --> B
    D --> B
    E --> B
```

## 2. 页面草稿与状态

父页面只在用户明确点击“编辑”后持有一个 `BaseDataDraft`：线路 metadata、stations、deviceStationBindings、sections、aps、tracksideApPlans 和 mrs。状态为：

```text
VIEW -> EDITING_CLEAN -> EDITING_DIRTY -> VALIDATING -> SAVING -> VIEW
                            ^              |             |
                            +--------------+------ SAVE_FAILED
READ_ONLY（无写授权）
```

`LOCKED` 和 `READ_ONLY` 读取正式数据，不创建草稿；每个可编辑子页进入编辑时，只使用 `GET /api/rail-transit/base-data/edit-snapshot?scope=...` 返回的作用域实体、必要依赖和同一 `base_revision` 创建自己的草稿，不从分页或筛选后的查看列表拼接。该只读接口不加载运行态、不触发 Identity rebuild，也不执行任何数据库写入；失败时保持锁定态。切换标签时仅对当前脏子页执行保存、放弃或取消切换，其他子页上下文不受影响；离开路由和关闭窗口保护所有未保存修改。保存或取消只销毁当前子页草稿并返回 `LOCKED`，保存失败保留原草稿和字段错误。

规划按 `station_id` 纯函数 reconcile：重命名保留 AP 数、VLAN 和备注；消失或禁用的历史行标记 `stale` 并保留；启用的普通站、车辆段和停车场都可追加默认规划行。规划资格不复用区间拓扑资格：`participates_in_direction` 只约束普通站参加主线区间生成。自动行按普通站正式顺序、车辆段、停车场稳定排列，同类按稳定 ID 排列；特殊节点保持原 `node_type`，默认 AP 数为 `0`、VLAN 为空。

## 3. 单事务保存

统一 changes 请求在 revision 校验后按以下顺序执行：

```text
站点 -> 设备 station_id 绑定 -> 区间 -> 轨旁 AP -> 逐站规划 -> 车载 MR
```

SQLite 使用一个 `BEGIN IMMEDIATE`；任何稳定 ID、引用、唯一性或完整性错误都整体回滚。提交完成后仅在 Identity 来源 revision 变化时刷新 AP Identity 一次，并在响应前收敛已提交 WAL。普通 GET、搜索和业务查询只读既有索引，不初始化、不修复、不写缓存。

## 4. 轨旁 AP 业务投影

业务行分别公开 `switch_station_id`、`ap_station_id`、`planning_station_id` 和 `effective_station_id`，并返回 `station_consistency_status/reason`。三个来源一致时使用该 ID；存在冲突时不按名称或 VLAN 选边；只有规划有 ID 时可作为规划口径的有效站点，并保留原因诊断。

LLDP 关联 FIT-AP 只接受规范化后的完整 AP 邻居/Chassis MAC 精确等值。设备管理中的当前车站交换机候选端口和 AC FIT-AP 运行态构成业务行主来源；交换机缺少正式 `station_id` 时仍保留设备管理站点文本和候选端口，基础 AP 资料只在精确命中时补充稳定关系。明确排除或多条基础资料不能被 LLDP 覆盖；基础 AP 完全未命中时，交换机有效 `station_id` 可直接作为只读运行态站点投影，缺失 ID 时只允许设备管理 `station` 唯一规范化命中当前正式站点后投影。该站名匹配只解析交换机归站，AP 仍由完整 MAC 精确关联；站名歧义、多站同 MAC、无证据和建设阶段不一致均保持稳定关系未解析。AP 名称、VLAN 和历史接口名称不参与 AP 绑定。

当交换机侧尚无 AP MAC 记录、但 AC/FIT-AP 已保存上联 LLDP 身份时，可在同一局点内按稳定交换机 UUID、唯一 Chassis/MAC、唯一管理地址、唯一规范化 system name、明确设备别名的顺序解析上联交换机。该 system name/IP/MAC 只识别交换机，不直接识别 AP，也不跨局点或以模糊相似度匹配；多候选返回 `SWITCH_IDENTITY_AMBIGUOUS`。交换机站点和逐站规划有效后生成 `ac_lldp_switch_identity` 只读投影。该投影不写入基础资料、设备绑定、规划或 AP Identity，也不把交换机接口提升为 AP 身份。每个业务请求固定一次 AP Identity 健康状态，逐行解析只读索引且不触发 rebuild。

FIT-AP 运行态由 AC 原始状态统一判定：`R/M`、`R/B` 为在线，其余明确状态为离线，完全没有状态证据才为未知。轨旁业务从 FIT-AP 光衰事实读取最新 AP Rx，并通过共享业务函数按严格小于系统光衰告警阈值（默认 `-13.99 dBm`） 判异常；等于门限正常，空值、无效值和过期值未知。兼容字段 `ap_optical_status` 表示 AP 业务光衰，`ap_device_optical_status` 单独保留模块自身门限结果；轨旁交换机侧业务判断使用相同阈值，模块原生诊断单独保留。交换机连接成功且明确返回无光模块时才可判定无光/无光模块；连接成功并采到 RX/TX 时按实际功率判定。TCP/SSH/认证/超时等连接或采集失败不得推导为无光，也不得把上一轮成功样本冒充为当前 Current：业务行将当前 RX/TX 留空，上一轮有效值通过 `switch_last_known_rx_power`/`switch_last_known_tx_power` 保留，并同时标记 `switch_optical_data_status=stale` 与 `switch_optical_status=collection_failed`；从未成功采集的端口保持 `not_collected`/`unknown`。通用光模块原生诊断保留设备自身门限。

轨旁 AP 全部、站点和单 AP 更新均刷新目标 ZTE 交换机的接口 brief 与光模块 brief。接口 brief 的当前管理、物理和协议状态覆盖旧运行态；该命令不返回的 PVID、Native/Tagged/Untagged VLAN 和端口模式继续按规范化接口名继承最近有效快照。轻量更新不追加逐端口详情命令，也不以空或解析失败的接口结果覆盖上一份有效接口数据。

轨旁 AP 业务工作区使用 `singleton` KeepAlive 保存同一次运行中的查询条件、成功结果、分页、范围弹窗、当前任务和表格滚动位置。普通页面往返不重新读取；数据超过五分钟或相关设备详情/光模块、AC FIT-AP 资源/详情/光衰、轨旁光衰任务完成时，页面保留旧结果并后台刷新，失败继续展示最后成功数据。同一任务终态只触发一次失效；局点切换立即清空旧局点投影并递增请求代次，迟到响应不能回写。

业务行按目标类型显式区分外部终端契约。车站交换机只使用生成业务行时已经确定的 `devices.device_uuid`，继续走设备管理通用预检与批量启动接口；轨旁 AP 只使用同一业务投影中已精确关联 FIT-AP 资源的 `ac_device_uuid + ap_uuid`，并复用 AC 管理的 FIT-AP options/launch API。AP MAC 与当前轨旁 AP 两列提交同一组稳定 ID，不查询设备管理中的 AP 记录，不使用 AP 名称、MAC 前缀、Radio MAC、首条同名结果或 AP Identity shadow 结果。DTO 只返回语义 ID、可用状态和不可用原因，不返回凭据、程序路径或启动参数；缺少 AC/AP ID、管理 IP 或明确在线状态时保持不可用。

本机 V2 FIT-AP 光衰历史按所选 AP 管理地址列出任务。逐条回放需匹配局点、启动、Task、Session、终态和 Facts 数量，再核对该条收据与原始报文。已保留原文的失败或仅 Raw 任务可核实回显，任务状态保持原样。无收据的失败、取消或排空未确认的记录仍可查看状态，页面不读取其他任务的原文补位。

## 5. 迁移与兼容

数据库初始化幂等增加物理关系列和索引，并为已有正式站点/区间主记录补齐确定性 ID。对升级前已存在、仅缺 `station_id` 的轨旁 AP 基础记录，业务查询可按记录自身站名经既有 `canonical_station_name` 规范化后的完整名称唯一等值命中当前局点正式站点，从而建立只读兼容投影；零候选或多候选继续排除并返回诊断，不写库、不跨站、不使用模糊名称，也不据此生成 AP 规划。跨表持久关系仍由 `scripts/maintenance/backfill_trackside_ap_station_identity.py` 在数据库副本上迁移：默认 dry-run；apply 必须提供报告哈希和 `APPLY_RAIL_BASE_IDENTITY_BACKFILL` 显式确认。报告分别列出主记录、设备绑定、AP 站点/区间和规划关系的既有、安全、歧义、未解析与已应用数量；歧义项不写入。

迁移不自动寻找正式局点，也不删除历史行。执行方在 apply 前保留原数据库副本和 dry-run JSON；校验或事务失败时脚本回滚本次写入，已提交结果需要回退时以执行前副本恢复，并重新构建一次 AP Identity。应用前哈希不一致必须重新 dry-run，禁止拿旧报告覆盖后续修改。

旧规划导入 API 仅兼容保留。当前 schema v4 模板必须携带车站 ID；带“组成员站点 ID”的旧模板可从文件内一一对应的 ID 恢复，只有站名而没有稳定 ID 的行必须报错，不查询主数据名称兜底。

Online FIT-AP 的 LLDP 未关联行同时保留 `observed_*` 与 `planning_*` 投影：观测交换机按
device ID/chassis MAC/管理地址/system name 稳定优先级解析，规划缺失不再被误报为
`SWITCH_NOT_FOUND`。通用 `H3C` 且无稳定身份时返回 `INSUFFICIENT_LLDP_IDENTITY`，不使用模糊名称匹配。

## 6. 验证基线

- 前端：各子页独立锁定/解锁、作用域编辑快照、受控组件、纯 reconcile、10 个普通站加 1 个车辆段生成 11 行规划、跨标签隔离草稿、三选项切页保护、只读禁用和作用域保存。
- 后端：物理 schema 迁移、26 台设备/11 站来源候选、完整只读快照与同 revision、稳定绑定、事务回滚、AP Identity 单次刷新、GET 文件指纹只读且不加载运行态、LLDP 精确 MAC、迁移脚本幂等与哈希确认。
- 所有数据库写入测试仅使用临时目录或明确的数据库副本。

## 7. 表与 DTO 字段责任

| 表/DTO | 关系字段 | 展示/证据字段 | 写入约束 |
| --- | --- | --- | --- |
| `devices` | `station_id` | `station` | 新关联只写 ID；文本不作外键 |
| `ap_extension_points` AP 记录 | `station_id`、`section_id` | `station_name`、`section_name`、来源行 | ID 必须引用当前草稿或已存正式记录 |
| `ac_trackside_ap_plan` | `station_id` | `station_name` | unified 模式按 ID 唯一；旧 VLAN 表不参与读取 |
| `StationSourceCandidateDTO` | `matched_station_id(s)`、`proposed_station.id` | `candidate_id`、issues | `source_device_ids` 与选定 ID 一起进入草稿 |
| `TracksideApDTO` | `station_id`、`section_id`、`identity_entity_id` | 名称、关联状态、LLDP 建议证据 | LLDP 建议只有用户应用后才进入草稿 |
| `TracksideApPlanRowDTO` | `station_id` | 名称、relation status、候选 ID | 无有效 ID 的历史行必须返回，不得过滤或自动绑定 |
| `TracksideApBusinessRowDTO` | switch/AP/planning/effective 四类站点 ID；交换机/AP 终端设备 UUID | Identity、LLDP、一致性原因、终端可用状态 | 只读，不反写基础资料、规划或设备凭据 |

## 8. V2 原生轨旁区间资料筛选

V2 正式轨旁页的「区间资料」可跨页筛选 `not_recorded`（未登记区间）和 `segment_recorded`（已登记区间），仅依据 Static 中实际保存的 AP 区间关系。未登记区间不代表设备离线、没有 LLDP 或已确认轨旁归属。动态事实不可读取时仍可筛选区间资料，LLDP 与光衰保留不可用。

列表与现有 Excel 导出共同接收 `planning_state`，可与名称、直属组织和观测状态组合。单独选择区间资料状态也可导出对应范围，复用现有 10000 个 AP 有界扫描和冻结读快照，超限拒绝且不截断。工作簿的「证据范围」记录区间资料筛选条件，业务表继续使用原有 12 列。

区间资料和观测筛选只限定列表与导出。上方 KPI 保持已应用名称/组织的基础资料范围统计，整站光衰范围核对继续枚举完整已登记组织，不因当前区间资料筛选缩小采集对象。选中 AP 导出仍只使用明确 ID，不能同时混入筛选条件。

V2 轨旁 AP 关联将 LLDP 管理 IP 与 Static 管理地址按 IP 语义规范化后比较，但保留已报告的原始字符串用于 Current 与历史证据。交换机端口的邻居 IP 与 LLDP peer 也按同一语义比较，不能因 IPv6 文本表示不同丢失已核验端口证据。唯一匹配后仍需核对正式站点归属。AP 与报告交换机都直接绑定到车站、车辆段或停车场，且组织 ID 不同时，关联保留 `ambiguous`，业务页和工作簿不选择交换机或接口，不授权该 AP 的交换机下钻或采集。同名组织仍按不同 ID 处理。原始 LLDP 报告和 Current 观测不改写，独立 AP 光衰保留。线路、其他组织、子组与未登记直属组织不自动推导为站点冲突。
