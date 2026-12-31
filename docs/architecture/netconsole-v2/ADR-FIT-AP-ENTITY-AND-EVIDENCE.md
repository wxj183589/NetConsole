# B215 ADR：FIT-AP 独立实体、类型目标与证据恢复

## 状态与范围

- 状态：**PROPOSED / 待独审与总控签收**。本文裁决为实施候选，不表示生产合同已冻结。
- 源码基线：`cc3063967381ad9603ef76c0c6391deb5fa0f115`；仅设计，无 DDL、Schema 实装、迁移、建库或数据根操作。
- 选定方向：方案 A，普通设备与 FIT-AP 物理分表、局点内共用整数签发、跨域精确类型引用。AC 仍为普通设备。
- 硬边界：AP IP 仅来自 AC 核证采集的观测。**无 AP address_id、租约、地址有效期、地址 successor、专用 DHCP 改址**。普通设备地址合同不变。
- 不兼容旧 V2 数据模型、不迁移 V1/V2 旧库；历史资料只作设计来源。当前产品保持原样，直到新模型独立验收及另行批准切换。

## 1. 输入取舍与当前事实

| 输入 | 来源与取舍 |
| --- | --- |
| D17-G 群审结论 | 群消息 97–99：解码命令文本不等于传输原字节；旧 AP 地址与双来源绑定准入不能原样搬入。作为设计约束，不计运行验收。 |
| Dot D17 | [固定输入](https://github.com/wxj183589/NetConsole/blob/97bfdbe006ca88761f0152bad69cf3d432ebd5d1/docs/development/V2-D17-AC-inventory-receipts.md)描述其自身基线的必需命令回执、可选事实及合法空库存边界；不是本主线已实现声明，不合入 Dot 分支。 |
| CW W319/W321/W324 | [固定设计提交](https://github.com/wxj183589/NetConsole/tree/6dd4423722c6bed8072df85cca43562eaee1deca)：采纳实体分离、原证据回放和负例意图；**拒绝 AP 独立自增序列**（不能保证选定方案的全局不碰撞），拒绝仅凭 APID 优先命中稳定实体。W321 的归属检查拆为派发时当前归属与回放时原归属。 |
| 当前主线 | [实体/地址/来源 FK](../../../src/netconsole/repositories/v2_integer_foundation.py#L1375)、[任务地址强制字段](../../../src/netconsole/repositories/v2_integer_foundation.py#L297)、[原光衰核证](../../../src/netconsole/application/rail_transit/v2_persistent_fit_ap_optical.py#L325)。这些是待适配旧合同，不是新 schema。 |

## 2. 身份与归属裁决

### 2.1 统一签发，分离业务实体

逻辑登记 `resource_identities(resource_id, resource_class)` 只保存局点内整数及不可变类别：`DEVICE` 或 `FIT_AP`。这不是实体镜像，不保存名称、IP、物理属性或业务状态，也不作为普通设备列表来源。

- `devices` 只保存 switch/ac/mr/other；`fit_ap_devices` 只保存 AP。两者使用同一签发权威，不各自自增、不分奇偶、不按来源编号生成 ID。
- 全局范围是**受信局点谱系**中的资源整数；跨局点/数据根仅同号不等价。所有读取和签发先核对已授权局点谱系、原生根身份及当前 writer。
- 登记类别与实体恰好一对一，同一 Static 事务完成；错类实体、双表同号、提交后的孤儿登记、悬空实体、类别修改均必须在数据库提交边界拒绝。单向 FK 或仅 API 验证不够；精确约束机制由 DDL 切片证明，不在本 ADR 给出未验 SQL。
- 普通 `management_addresses` 及 ports/MR 车辆关系只引用 DEVICE；AP 专属位置、物理证据、替换关系引用 FIT_AP。泛化 source binding 指向登记身份并核验类别；相同 source/generation/local ID 不能自动改指或混淆类别。
- 普通设备与 AP 实体登记均纳入同一 writer/gate；普通设备 CRUD/导入/批量/凭据/终端及通用采集不能接受 AP 资源 ID。混合写批次整体拒绝，不能部分写后报错。

### 2.2 签发高水位与恢复

正常未提交事务内分配且从未外发的候选号不算已签发。提交或对外发出受信签发凭证即进入不可复用集合；恢复不能仅信 SQLite AUTOINCREMENT 或待导入包的 max(id)。

1. 单一 Native writer 以局点谱系、writer fence 和签发意图保留可信单调下界；受保护签发记录与 Static 发布链相互核证。
2. Static 提交与外部发布不是同一事务。若高水位预留已落盘但 Static 回滚，允许烧号；不允许凭旧快照回退后复用。
3. 重启取受信分配/预留链及当前已核证 Static 的可信最大下界。冲突、断链、旧副本或无法围栏前写者时只读/未确认，不猜补、不降下界。
4. 同模型快照可保留实体 ID，但普通导入包/副本不是继续签发授权。复制/恢复后只有原生谱系及唯一 writer 接管证据完整才允许写；同局点双根不得同时写。
5. 新局点由独立授权初始化，不将原局点降号伪装成重建；本轮不操作既有数据根。

**实施前必签**：CONTROL 独立最新签发头的字段、认证与持久顺序，预留烧号与 Static 提交/发布顺序，跨根 epoch/writer 围栏与旧 writer 提交拒绝机制均尚未冻结。不得仅调高旧快照的 max(id) 放行，不得把 CONTROL 头复制到第二根当作接管授权；这些机制必须经独审与故障注入签收。

字段、状态转换与强退负例见 [B216 签发与恢复合同候选](FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md)；该增量仍为 PROPOSED，不改变本 ADR 的实施阻断状态。

### 2.3 AP 实体、核证绑定与 AC 归属

- AP 物理证据与归属是独立轴；名称、APID、IP、单个来源 local ID 均不是稳定主身份。规范化 MAC 需有厂商/机身语义及原出处，SN 存在时必须核对，无充分证据保留 UNRESOLVED/AMBIGUOUS 观察，不签发 confirmed 实体。
- 不按 SN/MAC 单字段全域唯一武断合并；同一已证实体的重复观察幂等。跨 AC 同物理候选必须显式核证归属变化，不通过当前 IP 抢归属。
- AP 首次 confirmed 登记与第一条已证 AC 归属同事务。之后允许无已证当前归属的保留实体；无归属/冲突时历史可读、活动操作拒绝，不造 UNKNOWN AC ID。
- `fit_ap_ac` 表达归属代次：每 AP 最多一条开放核证归属；关闭/新开在同一 Static 事务，范围不重叠。AC 端必须是有效 DEVICE/ac，不仅“资源存在”。归属代次不是地址周期。
- AP 缺行、失败、断连不关闭归属/不退役。AC 退役须先显式处理开放归属，禁止 cascade；AP 退役保留身份 tombstone 与所有历史锚点。显式物理替换签发新 AP ID，只继承已批准位置，不继承原任务、Current 或事实。

## 3. 类型化目标与逐字段核证

下列为新目标版本的逻辑字段；确切 wire/schema 版本号由总控冻结，不能未经协调复用旧版本。类别不可由 operation 隐式推断。

| 目标类别 | 必填字段 | 禁填字段 |
| --- | --- | --- |
| DEVICE_ENDPOINT | 普通 device_id、address_id、role；AC 清单的 device 必须 kind=ac；冻结 endpoint 和 source binding | AP ID、AP 归属代次和 AP observation_key |
| FIT_AP_OBSERVED_TARGET | fit_ap_id、ac_id、assignment_generation、原 observation_key、绑定证据；直接连接操作还需由原核证观察冻结的 captured_ip | 普通目标 device_id/address_id/role，禁止借 AC address_id 冒充 AP 地址 |
| SITE_SCOPE | 原专用 run/session/stream 及该 operation 声明的来源范围 | DEVICE/AP 目标位；不能用 0 或空字符串占位 |

共同证据按 operation 明确适用项：site/谱系、launch、Task、Session、source/generation、operation、目标版本。Raw receipt、Tasks admission、Session、History terminal、批次/恢复凭证逐字段比较完整目标；不仅比 hash 或操作名。

AP 目标必须把两组来源显式分栏，不能用上述共同 source/generation 隐含代替：

| 来源栏 | 核证范围 | 拒绝条件 |
| --- | --- | --- |
| execution_source / execution_generation | 本次 AP Task/Session 的执行授权、目标类别绑定、writer/launch 与该 operation 的采集能力 | 用原 AC 观察来源冒充执行授权，或源绑定未支持 FIT_AP 类别 |
| observation_source / observation_generation | observation_key 所指原 AC Task/Session、AC 的 DEVICE 绑定及原 Raw receipt 中的出处 | 用当前执行源重写原观察来源，或原 AC 绑定/回执无法核证 |

两组来源可以合法不同；不要求 generation 数值相等，也不因相等而免核证。跨来源引用仅在明确支持的能力下、持有受信局点谱系与两侧绑定时准入；尚未实现该能力便拒绝，而非猜映射。终态与恢复保留两栏原值，禁止当前源代次覆盖旧观察出处。

AP 派发前重核当前 AC、归属代次、物理绑定、观察 freshness 和原生授权。观察过期或当前 IP 已变，拒绝并要求复采/重审；不自动改拨。**已接纳后的历史结算始终使用原目标**，当前改派/退役只阻止 Current 晋升，不把有效原 Raw 改记到新归属。回放不要求原归属仍是今天的归属，但必须证明其原始存在。

AC 清单是一项 DEVICE_ENDPOINT Task，不为每个 AP 行伪建采集任务。History 的 AP 行可以关联未决观察；实体 ID 为空必须同时保留明确未决原因，不把空实体转成已确认 AP。

## 4. Raw、命令回执与稳定观察键

- 当前 SSH 边界取得的是库返回的解码文本；Raw envelope 必须标明表示层、编码/封装版本、命令 ID/顺序、成功/拒绝/截断/取消状态、原文本及摘要。不得称为网络传输原字节，不为纠错修改原 Raw。
- 原始事实键固定为 `(original_ac_task_id, observation_kind, observation_ordinal)`，由封存的命令/块/行定位确定；同 Task 内 kind+ordinal 唯一。保存 parser/projection 版本及定位证据，不按过滤结果或当前实体数组重编号。
- 跨命令关联只用同一次 Task/Session/generation 的核证回执。名称或 APID 可用于候选对齐，但多候选、冲突、缺必需字段不得取首/末行；身份绑定须有独立物理证据。
- 成功主清单与其 profile 声明的必需身份命令完整才有主库存发布资格。命令诊断返回、缺回执、截断、解析失败、取消均不得凭其他命令的一行覆盖主库存。
- 完整且明确的空清单可记录“本次未观察到”的批次事实，但不删除/退役实体、不清空最后有效逐 AP Current；陈旧/缺行状态另行展示。
- 可选命令失败只影响该种事实；有效独立事实可留 History，但不能为未知 AP 伪造 confirmed 绑定。重复行和相同文本不同 ordinal 不做内容去重，重放同一完整观察键才幂等。

## 5. 四库权威、提交与恢复裁决

| 层 | 权威/保护 |
| --- | --- |
| Static | 分配类别、实体、已证物理身份、AC 归属/位置/替换、原意图到 ID 的精确绑定及发布见证；不保存 AP 地址实体 |
| Tasks | 原接纳目标、writer/launch、Session/source/generation、投影意图及生命周期；AC 批次按批次意图管理，行映射保留完整观察键 |
| Raw | 先无替换封存 payload/envelope 与回执；原文件 pin、locator、长度、摘要和目标可核证；文件与四库不是单一 SQL 事务 |
| History | 原观察、未决原因、绑定版本、任务终态索引和回执；事实可物化或核证重解析，必须声明方式，不强造统一 Facts 表 |
| Dynamic | 仅已核证、已发布身份下的最新有效投影，携原完整观察键与归属代次；失败不能覆盖有效 Current |

### 5.1 去重单位与发布意图

签发决定的稳定业务锚是受信局点谱系下的原 AC Task 与 observation_key（含 kind/ordinal），跨所有批次意图仅允许一个不可变决定，决定包含已签发/已绑定 AP ID 或未决处置及其原证据。receipt 摘要、目标版本、parser/projection 版本是该锚的核证属性，**不是重新签发的命名空间**。

批次意图仍精确记录原 AC Task/Session/observation_source/generation、原 Raw receipt、目标与投影版本及行清单；其 key 变化不能绕过稳定业务锚。相同锚且全部原输入一致只读回原决定；同锚换摘要、换目标/归属、换原行定位或换物理证据为冲突，保留原决定并拒绝重新领号。合法重解析只追加带版本的派生解释，不更新原签发决定、原 Raw 或原事实；若确需重新核证实体，须独立显式裁决流程，不能借 parser 升级自动执行。

冻结解析结果清单与每行 confirmed/unresolved/ambiguous 处置后，Static writer 在一个事务提交该批已批准登记/绑定及 intent→ID；任何分配约束失败整批回滚，不把已回滚映射用于投影。可选未决行是计划内结果，不等于 SQL 部分成功。Static 成功发布前不能宣称新实体可采集或让它进入有效 Current。

### 5.2 中断窗口

| 窗口 | 恢复必要证据 | 唯一允许动作 |
| --- | --- | --- |
| Raw 未封存 | 原 Task/资源退出状态 | 保留原失败/未确认，无 Static 自动登记或有效事实 |
| Raw 已封存，意图未持久化 | 完整原 Task/Session/receipt、parser 版本和唯一写者接管 | 重建同一意图或保留 Raw-only，不重复 SSH |
| 意图存在，Static 未提交 | 原 Raw、冻结批次清单、可信高水位，确认旧 writer 已退出且无对应提交 | 重试原 Static 意图，允许烧号，不猜实体 |
| Static 已提交，发布回读丢失 | 原受保护发布见证、前后摘要、精确 intent→ID、writer fence | 仅补同一 Static 发布，不分配第二组 ID |
| Static 已发布，后三库未提交 | 原意图、同一已发布身份及归属、Raw、无冲突终态 | 原目标提交 Facts/允许的 Current/终态，不重派采集 |
| 后三库已提交，响应丢失 | admission/Session/History/receipt 及批次行清单逐项相同 | 返回既有结果；Current 已被更新不使原幂等读取失败 |

复用现有 Tasks 主库附加 History/Dynamic 的已核证 DELETE-journal 事务机制；**不声称 Static+文件+后三库原子提交**。新意图、版本和发布 kind 必须显式实现并故障注入后才有能力开关，不能把旧 AP 改址凭证改名即用。

恢复唯一性必须同时证明旧进程退出、原生 guard/原 writer 身份与新 fence。超时/无心跳不等于退出；活写者、旧 fence、未知 kind、缺行映射、坏 receipt 或分裂签发链均失败关闭。无原 Raw 的 Static 新身份、无 Static 见证的 intent、已终态但行清单不符，都报告精确孤儿/冲突，不自动删除、改 ID 或重造事实。

### 5.3 Current 的晋升与保留

以可信 source/generation 及持久接纳顺序/原任务与观察序号确定稳定顺序，不以设备时钟或 IP 字符串排序。字段族分别更新，缺字段不表示有效清空；显式 null 只有 profile 定义且核证时才可作为值。旧归属、旧 fence、较老观察、失败、部分必需回执、未决身份都只能保留历史/诊断，不能覆盖有效 Current。退役 AP/失效 AC 不提供活动 Current，但历史锚点不删。

比较域限定同一 AP、字段族、已证归属 revision 与观察来源谱系；比较键包含受信观察来源代次、持久接纳顺序和原 task/kind/ordinal。不同来源没有经批准的全序映射时视为不可比较，不能按 generation 数值、接收时间或摘要字典序强行取胜。同域同序且证据/值完全一致为幂等；同序异证据或异值为冲突。不可比较、同序冲突均保留有效 Current，原证据可核证时仅入 History/诊断，不虚报晋升成功。

派发前检查不替代提交检查。Current 提交须在与 Static 改派/退役共用的 gate/等效互斥内重新核验 AC/AP 生命周期 revision、归属 revision 与 writer fence，并保持至 Dynamic/History/Tasks 提交完成；若采用 CAS，必须证明其覆盖相同竞态窗口。核验后提交前发生改派/退役、恢复期间已有较新 Current 时，原事实按原归属 History-only，Current 零覆盖。SQLite 跨文件 FK 不能提供这项互斥，具体 gate/revision 协议仍为实施前冻结项。

## 6. 正负例与验收矩阵（全部待实施，NOT RUN）

| ID | 正例 / 负例 | 必验结果 |
| --- | --- | --- |
| I01 | 普通设备/AP 并发签发，重启继续 | 单一 ID 空间无碰撞，恰一类别实体，原地址只属 DEVICE |
| I02 | 错类 FK、双实体、孤儿登记、改类别、AP 挂普通地址 | 提交拒绝，事务零部分写入，FK/integrity 检查无残留 |
| I03 | 预留后回滚、Static 旧快照恢复、双 writer | 可烧号但不复用；无法核证高水位/围栏只读，活 writer 接管拒绝 |
| I04 | 同模型导出首导与冷启；旧模型误标新版本 | 身份/类别/高水位及表白名单一致；不支持包明确拒绝，不迁移旧库 |
| T01 | AC 清单、独立 AP、站点监听三类目标 | 必填/禁填明确；同号错类、假 address_id、错 site/source 拒绝 |
| T02 | AP 改派后原任务完成与历史冷读 | 原归属可核证历史保留，不能晋升新归属 Current，不重拨 |
| T03 | 执行与观察来源/代次合法不同；交换两栏或强制等值 | 支持能力且两侧绑定/回执分别成立才准入；换栏/缺能力拒绝，历史出处不被当前执行源覆盖 |
| R01 | 同强证据重复盘点；同名/APID/IP 不同物理证据 | 前者幂等，后者不按弱字段合并；冲突保留原因与 Raw |
| R02 | 主命令拒绝/缺失/截断、可选失败、合法空库存 | 按第 4 节区分，原有效 Current 不被失败/空批次清除 |
| R03 | 同文本两行、过滤/Parser 升级后回放 | ordinal 与原定位不变，不以内容去重或重排键；不改原事实投影 |
| R04 | 同一原观察更换 receipt 摘要/目标版本/parser 版本形成另一意图 | 跨意图稳定锚仍仅一决定；换摘要/输入冲突拒绝，新解析仅追加派生解释，不再次签发 |
| X01 | 第 5.2 节每个提交前后窗口强退 | ID/任务/receipt/行映射仅一次；坏见证/未知 kind/活写者拒绝 |
| X02 | 终态响应丢失后 Current 又刷新 | 原 Task 幂等读取成功，不要求 Current 等于旧值，不覆盖较新观察 |
| C01 | AP IP 变化/相同/缺失，旧 generation/失败迟到 | AP ID 不变；同 IP AP 独立；缺行/坏事实不覆盖较新有效 Current |
| C02 | 同域同序异证据/异值，跨来源无批准全序 | 不选首末或比较 generation 数字；有效 Current 不变，可核证原事实仅 History/诊断 |
| C03 | Current 核验后提交前改派/退役；恢复前已发布较新 Current | gate/revision/fence 核证阻止旧发布；原事实仅按原归属入 History，不覆盖新 Current |
| I05 | 旧快照仅调高水位、CONTROL 头复制第二根、旧 writer 继续提交 | 均不形成写授权；独立最新签发头/epoch 围栏未证明则拒绝写入，保留原分配记录 |
| L01 | AC 退役、AP 失联/退役、显式换机 | 开放归属门禁、非级联历史、失联不退役、新物理 ID 不继承任务 |
| P01 | 普通 CRUD/批量/导入/终端混入 AP；AC 域读写 | 普通入口拒绝且零写入，AC 域按有效归属授权，原历史读不反查当前 IP |

每例至少核对 Static、Dynamic、Tasks、History、原 Raw/receipt 摘要及 writer/连接资源；不能仅断言 HTTP 状态。先新 TEST 四库完整性/DDL exact-match/索引及高值 wire codec，再正式 Product、Windows 进程退出、最后 GUI/现场。设计文档检查不算这些测试通过。

## 7. 实施依赖与不在本轮范围

- B：总控签收后独占公共身份、Static 签发/快照/初始化合同；D 协调跨库意图/恢复；C 以同一目标版本实现 AC/AP 入口；E 管观察事实与时点；A/F 适配既有引擎/Owner，不另造 AP Scheduler。
- A188/A189、F200 等独立完成项不重做。B214 是旧模型隔离证据，不能要求新 AP 地址表；仅复用不同物理身份/原 receipt/冷读意图。F201 G0 解析回归不依赖 AP 分表落地。
- 不把 ADR 合入等同于 Schema/数据库批准；C/D 生产修改等合同冻结。精确新版本号、DDL 约束实现、profile 必需命令/可选 null 语义、受保护高水位/意图格式须由对应切片列字段、独审并统一签收后启动新 VLAB。
- 当前 MODEL/CODE/PRODUCT/WINDOWS/FIELD 均未因本设计获验收；未重建开发数据根，未创建任何数据库，不打包、不做 RC/长稳。
