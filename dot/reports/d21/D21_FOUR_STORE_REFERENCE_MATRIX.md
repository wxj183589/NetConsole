# D21-03｜四库身份引用独立核证矩阵

**裁决：PASS（固定源码对照及架构方向），PARTIAL（B215/B216 仍仅为提案、四库消费者尚未改造），Product / Windows NOT VERIFIED。不得据此变更正式 Schema、重建数据库或执行采集。**

## 1. 本轮证据边界和主线真实增量

- 指定主线与父任务 GitHub 实际回读一致：`3ace2693f1a05231feac9c35976a32c3235f1d89`。以下源码、设计、定向测试均通过 `git show SHA:path`、`git grep SHA -- src`、`git diff` 对固定对象只读检查，行号以该 SHA 为准。
- D20-PRE 基线 `cc3063967381ad9603ef76c0c6391deb5fa0f115`；独立证据 `a0a3a741cea7faa374a11d1de2abb6847ddae7bc:dot/reports/d20-pre/`。既有真实证据 D17–D19 `d86cf8040734bf9f3c228eec638491f8c60eccb3`；D13 `97bfdbe006ca88761f0152bad69cf3d432ebd5d1`。本轮不读取原库或 Raw，不复跑 D13、D17–D19，不运行测试/故障注入，不修改任何业务源文件或正式 Schema。报告各行的“当前源码”证据等级为 STATIC_SOURCE；D17/D18/D19 数量与业务界限为既有 VERIFIED_DATA；设计为 DESIGN；Product/Windows 原生闭环尚无证据。
- 从 cc306396 至 3ace2693 共 7 个提交：`312d6d36e` B215 ADR，`04704902e` 阻断澄清，`87701676d` D19 五个 G0 fixture/test，`9a9e33079` 普通 AC exact stop drain，`d807c1d7b` B216 签发恢复合同，`3e86f7144` 全权威回滚外部触发边界，`3ace2693f` D18 两样本 history fixture/test。实际生产差异仅 `src/netconsole/backend/v2_product_runtime_ac_resources.py` 七行变更，非新身份 Schema。没有 `resource_identities/entity_registry/fit_ap_devices` 的生产实现，也没有 B215 三类 typed target 的生产定义；在固定 git tree 用上述名称及 `DEVICE_ENDPOINT/FIT_AP_OBSERVED_TARGET` 搜索源码无有效定义（服务中 legacy 局部变量名称不是实体 DDL）。因此不能从 ADR 表名推断签发已实现。
- D20 基线矩阵的核心 DDL/消费者事实未变，但 B215 进一步消除了“若 AP 需要直接连接则也许可使用 AP 专属 address_id”的不确定性：新模型明确没有 AP 地址实体；直接连接只能冻结原 AC 核证观察的 captured_ip，不借 AC endpoint 冒充 AP。新契约必须统一替换旧消费者，而不能保留永久兼容 adapter。

## 2. 目标身份合同（设计核对，不是实施）

采用 D20 推荐原则 A：局点谱系共享唯一资源 ID 命名空间 + 两张独立实体业务表 + 显式类型。B215 ADR（`docs/architecture/netconsole-v2/ADR-FIT-AP-ENTITY-AND-EVIDENCE.md:22-52`）选 `resource_identities(resource_id,resource_class)` 做 Static 最小登记，DEVICE、FIT_AP 类别不可变，`devices`、`fit_ap_devices` 各自持有同号资源 PK/FK；B216（`docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md:7-35,37-66`）提议唯一本地 CONTROL authority 统一签发 ID（HEAD/anchor/reserve/epoch），Static 登记并非第二签发器；同谱系跨根的 native identity、writer gate/epoch 必须核证。**不另创建独立 entity_registry 分配表**；如沿用命名，应为同一 resource_identities 的逻辑名称，而非另一个可签发权威。普通 device_id 与 fit_ap_id 共享唯一数值空间；跨局点/根同号不等价。

B215 ADR 54-77 明确三个 typed target 及两套 AP 来源：

| 目标类 | 必需 | 禁止 |
|---|---|---|
| DEVICE_ENDPOINT | site/lineage/root/launch/Task/Session/执行 source+generation；普通 device_id、普通 address_id、role；AC 清单还要求普通 kind=ac | AP ID、AP 归属代次、AP 原观察键 |
| FIT_AP_OBSERVED_TARGET | 共用资源身份中的 fit_ap_id、AC id、assignment_generation、原 observation_key、核证绑定；独立 execution_source/generation 和 observation_source/generation；直接连接时冻结原 observed captured_ip | 普通 device_id/address_id/role、把 AC address_id 冒充 AP 地址、根据 IP/名称/单一 MAC/SN 自动定身份 |
| SITE_SCOPE | 精确局点谱系/原生根、run/session/stream、operation 对应站点来源 | 普通与 AP 目标位，0/空字符串及伪造 source/device |

execution 和 observation 的 source/gen 数值可不同；同值亦不豁免双侧来源验证。跨来源只在正式支持且已核证能力下才允许；未实现时拒绝，不以“要求数值相同”伪造确认。generation 在 source/scope 下解释，不作为全局时钟。AC 批次仅创建一个普通 AC DEVICE_ENDPOINT Task/Session；一个 AC 采集可产生 0..N 个 AP 观察，未决 AP 不创建假实体或假 Task。AP ID 若未知可为空（原因+候选+原证据明确），仅 confirmed 数据可进入有效 Current。Radio/WLAN 为 AP 从属资源，若是局部槽位，带 AP 和父资源范围；如果未来作为通用采集 target 再由 ROG 冻结相应类型/registry 扩展，不凭厂商 radio id、BSSID、SSID 推断全局身份。

## 3. 四库及证据链引用矩阵

所有路径省略 `src/netconsole/` 前缀。当前 schema 是普通/AP 混合的 v3 实现；“当前已存在”仅说明源码能力，不代表已真实运行。

| 库/消费者 | 当前真实结构、验证锚点（STATIC_SOURCE） | B215/B216 必需的类型化引用及变动（DESIGN） | 状态 |
|---|---|---|---|
| Static → 身份、实体和来源 | `repositories/v2_integer_foundation.py:1375-1398,1430-1447`：devices 自增、kind 含 fit_ap，management_addresses/ports/AP AC 两端同 FK；source_device_bindings 指 devices 裸 ID，无类别。1924 有 INSERT INTO devices。 | 唯一 CONTROL 签发正整数；resource_identities 最小不可变类别、各类独立业务表同事务且恰好一实体、禁止孤儿和双 subtype。普通 addresses/ports 仅 DEVICE；AP 来源 typed binding，source/gen/local id 不可重新指配。Static 提交见证及已发布位置证明唯一 writer/epoch/root。 | 新实施 NOT VERIFIED / P0 |
| Static → AC/AP 归属与退休 | `repositories/v2_persistent_fit_ap_target.py:43-63` 同快照检查 ap.kind、ac.kind、两者在役和旧地址/双 binding；`v2_integer_foundation.py:1754-1769,2856-2890` 仍混合实体归属/退役。 | AP 首次 confirmed 与首条有效 AC 归属同事务，之后允许无已证当前 owner 的保留身份；事实须携 `ac_id_at_capture+assignment_generation`，现任 AC 只能决定活动准入，不得回写历史。活动 AP 不得挂 retired AC。缺观察不自动 retire；AC 退休显式处理开放关系，AP tombstone/History/Raw 保留。 | 方向 PASS，目标 DDL / 约束 NOT VERIFIED |
| Dynamic → AP 光衰及状态 | `repositories/v2_integer_foundation.py:1139-1166` Current 按 `(fit_ap_id,address_id,interface)` 唯一并保存 assignment_period；`repositories/v2_persistent_fit_ap_target.py:12-34,43-63` AC 和 AP 必须不同 ID、同源 generation 且 AP 静态 address_id/role 非空。 | 不再使用 AP 普通 address 或 address_id 定 Current/准入键；正向为 typed AP + capture owner/assignment_generation + interface/typed subresource + 原 observation_key / 最新有效排序证据（仍须 ROG 冻结）；direct operation captured_ip 必须来自核证原 AC observation，缺失/过期 NOT_READY 并复采，不填造。History 回放保留原值、不需当前 owner 同一。 | 现有机制不适配新合同，P0 |
| Dynamic → AC 批次 Current | `v2_integer_foundation.py:1228-1238` 聚合 resources_json 按 (ac_id,address_id)；`repositories/v2_persistent_fit_ap_resources.py:99-149` 检查既有事实和 Current、同源旧 gen 拒绝并读回完全一致。 | 允许 AC 批次状态继续按 AC endpoint；但 AP 逐成员 confirmed Current 必须有不可歧义的 typed AP/member 原观察键/归属代次/发布 Static 见证；UNKNOWN/AMBIGUOUS 与缺行不是删除。空库存只记录本次未观察到，不清空最后有效逐 AP Current。失败或旧归属/旧 claim 不晋升；与 Static 改派/退役共用 gate。 | 旧聚合能力可重用，成员晋升合同 NOT VERIFIED / P0 |
| Tasks → admission、Session/Owner | `v2_integer_foundation.py:297-318,588-594,619-631` / `repositories/v2_persistent_collection_tasks.py:42-71` 仅共享 device/address/role/source/gen，按 operation 区分目标；光衰批次现有 AC≠device_id 约束；Session PK 与 task/session 对应。 | admission/session/parent/member/owner 完整 typed target、原 site/lineage/root/launch/writer、source gen/operation，以相同不可变目标进 Raw receipt、History terminal、恢复与取消。AC collector 与 AP subject 两轴；AP 目标的执行 source/gen 和原 AC observation source/gen 分开；旧数值匹配不足、不能以 op 猜类。 | P0，当前 typed target 未实现 |
| Tasks→普通 AC exact stop | `backend/v2_product_runtime_ac_resources.py:411-431` 新 `recover_parked_owner` 在非 batch 普通 owner 的 DRAIN_UNCONFIRMED retry 原 close/index proof，且 recovered 参与 DRAINED 判定；`433-438` 读取原 admission 和 task/history。 | 可复用 exact task/session/owner/control status，不是新 identity commit fencing；新契约还须保证 epoch 的写入围栏、AR/terminal 精确原 typed scope、原意图恢复不重新采集、禁止后继 task 错停。 | 源码增量 PASS；tests 存在未执行；原生 NOT VERIFIED |
| History → terminal/index | `v2_integer_foundation.py:320-339` operation/Task/Session/site/source/gen/device/address/role/outcome/receipt；`repositories/v2_persistent_fit_ap_resources.py:453-473` History+AC Fact 精确匹配，要求原 Raw 指针。 | 同一捕获时 typed target 版本、task/session、site/lineage、双来源、writer/launch、原归属；History 成功 FACT 或核证重解析必须绑定原 receipt/resolved identity/未决原因，旧历史不得被今天 owner/名称/IP 改写。读回已退役或改派旧事实仍按原 scope。 | 新目标合同 NOT VERIFIED/P0 |
| History → AP 行/Facts | `v2_integer_foundation.py:1241-1253` AC Fact 整包 JSON；`repositories/v2_persistent_fit_ap_resources.py:328-351` 按原 Task/Session/AC/地址/source/gen/clock/evidence/resources 验证不可变 Fact，且不依赖更新的 Current；`application/rail_transit/v2_persistent_fit_ap_resources.py:138-169,260-304` 解析现有身份附件并将资源排序。 | 新原观察键 `(original_ac_task_id, observation_kind, observation_ordinal)` 与原 Raw 位置固定，不按后来过滤/排序结果重编号。稳定签发决定按局点谱系+锚而不是 parser/receipt/target 版本作为分配命名空间。confirmed 行有 typed AP+AC capture owner/generation；unresolved/ambiguous 行 AP id 可空。保留两套来源/时间语义及失败事实、Raw；禁止把 AC whole batch id 当单个 AP 观察 ID。 | 当前聚合存储可复用但逐行键/跨库投影未落地，P0 |
| History → Raw optical 回放 | `application/rail_transit/v2_persistent_fit_ap_optical.py:325-353` 检查 session/locator/native file_id/receipt SHA，再反序列化旧 IntegerFitApRequest（含同源双绑定+AP address_id/role）；189-209 receipt schema1/2 + payload size/hash/time/assignment_period 精确比对。 | 新 receipt version 明确 target class、site/lineage/root/claim/Task/Session/source/gen/+AP 双来源和捕获 AC/assignment_generation、observed endpoint（直接时）。必需证据按操作区分，不允许把旧目标字段位置当新业务身份；新版本不得偷偷改写旧 Raw 或恢复时把旧 epoch 覆盖成新 epoch。旧站点不迁移；历史样本只作为设计与核证来源。 | 持久证据原语 PASS（源码），目标回放链 NOT VERIFIED/P0 |
| Raw-first → parser / 位置信息 | `application/rail_transit/v2_persistent_fit_ap_resources.py:307-325,357-416` AC 使用 session.send_command_timing 的输出 str、生成 envelope，异常时有 payload 则调用 persist_raw；正常回执在 _resource_rows 前持久化（存在 callback 才执行）；`v2_persistent_fit_ap_optical.py:94-146` 预先 pin native 根/文件对、地址/role验证，收集后 publish raw+receipt。 | 原 SSH 库文本不能冒充网络传输原字节。新 envelope 保存表示层/编码/命令、顺序、成功/拒绝/截断/取消、原输出及摘要；对 optional 命令失败及空主清单语义独立建模。完整 Raw/receipt 原生 ID/digest/locator 均核证后才允许 Static 意图/投影；只读 reparse 不重新 SSH；重放幂等以完整原锚及一致证据为准；拒绝相同锚改 digest/target 的再签发。 | 既有 Raw-first 基础可复用；新批次签发到 Current 物化全链 NOT VERIFIED/P0 |
| Radio/WLAN → 下属资源与历史 | `application/rail_transit/v2_persistent_fit_ap_resources.py:212-237,271-303` 按 name、radio_id 做 reported MAC claim、ambiguity/invalid/identity_unproven；APID 唯一才标 observed；BBSSID 溢出时原 Raw 仍保留，投影省略字段；无独立 typed AP Radio/WLAN 静态实体 schema。 | 资源 scope 由已核证 AP 和父槽位/typed 子资源固定；不依赖同名或单一 MAC/SSID 绑定。真实未知 radio、WLAN/拓扑允许 UNKNOWN，不作为新实体签发前提；影响 Current 的 identity/type/证据/父子关系仍必须严格拒绝冲突。 | PARTIAL（parser 观察基础），实体级链 NOT VERIFIED |
| API/Repository → 普通设备 | `backend/v2_persistent_catalog.py:211-231` 普通 route 请求里仍允许 kind=fit_ap；545-559 拒绝 payload kind=fit_ap 为普通写入，已有防线；`repositories/v2_product_runtime_targets.py:25-49,70-86` 泛用 endpoint 仍直接 join devices/management_addresses/source binding。 | 普通表物理隔离；所有普通列表、详情、导入、批编辑/退役、凭据/终端、普通任务都只能 DEVICE，类别字段不能由裸 ID/IP/operation 猜；错误类型/错站点/旧根/旧 launch 必须在创建任务/Raw 前拒绝。不能宣称 current 普通 API 全无防护，亦不能把已有 kind 检查替代新隔离。 | 现有 guard PARTIAL；新 Schema 全消费者替换 P0 |
| API/Repository → AC 专属 AP 发现和注册 | `backend/v2_persistent_fit_ap_discovery.py:102-135` 当前 register 需要 AP 管理 IP、MAC/SN、AC endpoint/role、证据 stamp；writer pin Current、原 Raw，验证原证据地址。现有选择式注册写入旧模型。 | AC 管理任务本身是普通目标；AP 作为独立 observation subject，以原物理证据核证，缺 SN 或 MAC 冲突仍保留 UNKNOWN/AMBIGUOUS 不签发 confirmed。用户要求 IP 仅来自 AC 观察，旧 AP 静态地址非空不得沿用；AP register/modify/replacement/assignment 专属 Repo、原签发 authority、证据/归属不可变。 | 真实数据可部分支持，P0 新契约尚未接管 |
| 站点级 SYSLOG | `v2_integer_foundation.py:316-317,337-338` 共享 admission/index 明确 SYSLOG 五项 source_id,generation_id,device_id,address_id,role 全 NULL；588-594 Session source/gen paired NULL。其他非 SYSLOG 当前五字段 NOT NULL。 | SITE_SCOPE 必须 preserving nullable scope；按操作比完整目标元组，SQL 用 IS/NULL-safe equality，不能给 SYSLOG 假 AP/device，个别 reporter 的解析映射另有证据域，不能补写通用目标。新 AP target 也不是全空，它使用独立 typed fields；不得用 SYSLOG NULL 规则为所有采集开后门。 | PASS（现有真实约束确证），新 typed migration NOT VERIFIED/P0 |

## 4. 真实数据适配对应与待冻结的四库语义

使用 D17 已有脱敏对账（`d86cf804...:dot/reports/fifth-phase/d17/D17-DATA-OWNERSHIP-VERIFICATION.md`），杭9 117 ordinary + 683 FIT-AP（3 AC，关系子数 0/189/494），杭10 76 + 950 FIT-AP（3 AC，0/0/950）。两线共 1633 AP 在已核证的 Static 快照中管理地址行和来源绑定均为 0，组织/区段未核证为历史拓扑。因此：

- 实体数量与父关系可以用于新物理表、ID 唯一性及关系负例；不可把未核证样本当作现成合法的直接 AP endpoint/双 source binding。不能生成假 AP IP、角色、地址 ID、射频槽位或站点/拓扑，以满足旧 SQL 非空。旧 schema 中已存在的操作不因此被判定为需要伪造数据；新契约明确无 AP address_id。
- AC 是采集主体和管理 owner；每次 AC “display wlan ap all”（用户称 “dis wlan ap all”）的 AP IP 为观测字段。原始 AC collector/Task/endpoint 与 AP subject 两种身份必须同时可复查。对于直接光衰，必须提供 freshness 的原观察，未核证不得启动；AC 间接采集能否支持特定光衰业务没有现场报文证明、保持 UNKNOWN，不能以现有 AC IP 替代 AP 实际通信端点。
- D18 已核证 244343 unresolved 原原因空、1349 ambiguous，有当前候选并非事件时间 Radio/拓扑核证；917630 matched 也不能从现时归属反推历史。新 schema 可以保留 NULL 未确认实体字段及原 observation/candidate、明确所缺证据，不要求所有样本都被“匹配”。9001 SYSLOG RAW_ONLY 五 NULL 是合法 site scope；此前三项误报不重复认定；9001 AP orphan 的用途/真实归属 UNKNOWN，无授权补造 AC。
- 光衰端点的直接访问授权、源绑定类型、执行源与观察源允许跨来源的能力须 ROG 与 B215 签发/来源合同统一冻结；两源 generation 比较仅在各自 source/lineage scope 内有意义。禁止按 IP、名称、MAC、序列号任何单项全域推断设备；MAC/SN仅作为有出处的物理核验证据，冲突留 ambiguous。

## 5. 四库一致性和恢复边界

现有 `repositories/v2_persistent_collection_tasks.py:168-187,190-243` 具备 Tasks 磁盘主库 ATTACH History/Dynamic、DELETE journal、synchronous=FULL、BEGIN IMMEDIATE、site metadata 检查、foreign_keys ON、commit/rollback 路径。是可复用的局部三库事务原语，不包括独立 Static 写与 CONTROL anchor/HEAD 及 Raw 文件，跨文件 SQLite 不存在可直接声明的有效 FK。跨库应核证精确 tuple 与持久见证：每个 store site/domain/schema/native identity，Raw receipt + byte SHA/locator，原 typed admission、session、execution/observation source/gen，任务终态/History index、成员键、发布 Static 见证和明确 Current 晋升/不晋升。Static 已提交但未发 marker 时不能让 ID 可采集；Current 提交与 owner 改派/退役和写者 fence 共享 gate，重启以旧捕获 scope 复核，不把旧 claim 改新。

B215 88-127、B216 37-66 提议 Phase S0–S5，Raw→持久意图→CONTROL reserve/anchor→Static commit/witness→发布→三库核证→FINALIZE。未充分见证则隔离只读；旧 authority 整体和 anchor 同位回滚、完全无外部信号时无法本地自证最新，这是 B216 明示自动保护范围之外的事实边界，不应追加虚假的自动回滚检测保证。原生锁、原子发布、epoch 全写入口围栏、跨根转移、异常冷启重复消费的实现与 Windows 强退测试尚未提供，均 NOT VERIFIED。单纯增加 resource_identities 或给库增加 FK 不够。

## 6. ROG P0 实施门禁和 Product 验收矩阵

| 优先级与项目 | 所需最小证据及负例 |
|---|---|
| P0-1 权威/版本/隔离 | B215/B216 签收并固定唯一 CONTROL 签发+Static resource_identities，独立业务表；按 schema/version/raw/DTO 统一发布，旧根不兼容、不给双写。空隔离 VLAB verification：普通/AC/AP 交错分配唯一、双实体/孤儿/类别改变/active AP 指 retired controller 均拒绝；退役不复用。 |
| P0-2 目标/来源/消费者 | 普通 endpoint 与 AP observed subject 拆分，所有 admit/cancel/History/Raw/API/Repo/owner 同一 typed tuple、两套执行和观察来源精确。不接受泛用 address_id 非空逻辑套 AP；site SYSLOG 五 NULL 合法；错误类、错根、错 site/owner、旧 claim/rev、伪造/重复 source bindings 负例要阻断且无副作用。 |
| P0-3 原始观察键与 Current | AC 成功库存0/2+未决样本、有截断/命令拒绝/optional失败，核证 Raw+命令回执后逐成员真实事实及固定 ordinal/offset；同锚同输入重复不发行第二 ID；改 parser/target/digest 冲突拒绝，允许解释版本但原决定不变。合法空/缺/失败不清空旧 Current；已证身份+发布+freshness 后才晋升。 |
| P0-4 跨库恢复/写者唯一 | 仅 ROG 隔离 VLAB 做 S1/S2、S3/S4、S4/S5 中断，原 Raw 哈希不可变，未定区间保守烧号，Static 已提交重读 witness 不重新分配，重启不可重采/重复事实或错终态；旧 epoch/错误根拒绝所有写入。全权威回滚需区分外部触发能力，不夸大本地保证；Windows 句柄与后代进程退出凭证。 |
| P0-5 历史读回及退役 | AC 换归属/退休，AP 旧 owner 的 History/原 Raw/事实身份仍可读；当前新归属不覆盖旧事实，旧 Current 不冒充新有效观察；Radio/WLAN scoped parent 关系不能串域；direct operation observed IP 过期拒绝（不研究地址周期）。 |
| P1（不阻断上面基础设计实施） | 不充分的历史 Radio/WLAN、拓扑/区段、位置继承、物理证据保持 UNKNOWN，不为了全覆盖推断；真实 AC 原命令、RFC5424、Radio 现场样本及长稳/性能尚缺，后续在 ROG 明确授权和产品闭环后补。 |

当前固定主线 `tests/test_v2_product_runtime_ac_resources.py:490,1076,2095,2317,2424,2734` 有 Raw-first/cancel、exact stop 后 recover、unconfirmed cold current、防 guard held finalize 及 terminal mismatch 等既有测试定义；新增 exact-stop code 与测试定义（1076）同增量。新增 D18 `tests/test_d18_mesh_history_evidence.py:24,32,55` 配对 local/peer、topology 负向边界；D19 `tests/test_d19_g0_parser_regression.py:19,29,55,81` 真实脱敏 fixture/Expected 仅 Parser。**本轮仅审阅定义，没有运行任何测试，也未见 Product 真实新 Schema 证据。** G0=19/G1=21/G2=0；以上清单不授权独立构建、改实现或 G2 升级。真实端到端应同时提供实际同 SHA Windows 正式 GUI→IPC→Owner/Scheduler→四库+Raw 原字节、正常/异常停止、资源释放、同站新进程冷读和重复恢复证据，D21 保持 WAIT_ROG_PRODUCT_EVIDENCE。

## 7. 最终结论

D20 的统一整数身份 + 物理分表仍成立，B215/B216 的 `resource_identities` 是同一登记逻辑而非新的独立分配空间；签发权威属于 CONTROL 且仍未实现。必须调整全部引用消费者，尤其 AP optical 普通地址和同源双 binding、AC 采集主体/AP 观测对象、AC 批次整包成员键、历史原归属和两侧来源、SITE_SCOPE NULL、普通入口与 AP 专属 Repo。设计方向支持，固定源码审阅 PASS；生产新模型、四库签发与恢复闭环 NOT VERIFIED，当前不得进入最终 Product 验收。真实数据足以支持第一轮部分身份/关联及 Parser/历史反例，不足以覆盖直接 AP 端点和 Radio/WLAN 实测等全部 Product 判据。维持所有 UNKNOWN，不重复 D13–D19，不修改 V1/V2、不运行 Product。
