# D21-01｜B215/B216 身份签发与权威恢复独立核证

- 状态：**架构方向 PASS；合同冻结 PARTIAL；现有生产实现 FAIL（不具备新双实体模型）；新模型 Product BLOCKED / NOT VERIFIED。**
- 指定/实际远端基线均为 `3ace2693f1a05231feac9c35976a32c3235f1d89`（2026-12-31，本轮 GitHub 远端回读由主控完成）。本报告所有主线源码均通过该固定 commit 的 Git blob 读取。
- 证据等级：**S**=固定源码/DDL 静态核证；**D**=已合入设计文档或逻辑推演，非运行证明；**E**=既有脱敏真实数据/既有报告核证（本轮不重采、不重算）；**T**=既有测试源码存在，非本轮实际运行；**P**=正式 Product/Windows 实际证据，本轮无。以下 PASS 限定对应等级。
- 只读边界：未打开原始数据库、未读原始 Raw/CONTROL 内容，未复制或篡改正式 CONTROL，未建库、未运行 Product、未执行故障注入或回归。只读源码与已脱敏 Git 证据。

## 1. 判定版本：B215/B216 仍是设计，不是生产切换

| 精确提交 | 本次核证结果 |
| --- | --- |
| `312d6d36e3033c8c01740031d2470370fc11681c` | B215 ADR 设计文档与架构 README；无生产 DDL。 |
| `04704902ec5aa70768ad56669e69c1fc6ee5d76c` | B215 签发、Current 冻结阻塞澄清；仅 ADR。 |
| `d807c1d7b4d472c8ed2bac41766a541e3d354bd9` | B216 独立签发/恢复候选合同与 ADR 链接；仅文档。 |
| `3e86f714403196f1b0ea0379e9639756e2ec16fe` | B216 整体权威回滚外部触发边界；仅合同文档。 |

固定 `git grep -n -F <literal> 3ace2693... -- src/netconsole tests` 逐项核对：`resource_identities` 0，`entity_registry` 0，`fit_ap_devices` 0，`CREATE TABLE fit_aps` 0，`managed_devices` 2（仅旧 RailInfrastructureRepository 返回值局部变量，`services/rail_transit/base_data_query_service.py:1808,1832`），`reserved_through` 0，`stable_decision_anchor` 0，`writer_epoch` 0，`binding_revision` 1（无关的 station_binding_revision）。再按实际 Schema/入口核证，不能将“搜索命中/表名”当成功能实现。

| 核证点 | 当前源码证据（S） | 现状 |
| --- | --- | --- |
| 一个整数空间？ | `src/netconsole/repositories/v2_integer_foundation.py:1375–1398`：`devices.device_id INTEGER PRIMARY KEY AUTOINCREMENT` 同时含 `kind='fit_ap'`。`fit_ap_ac` 两端均 FK 至 devices，有不等值 CHECK。 | 同一库内混合主表数值唯一 **PASS**；独立业务实体/受信谱系全局签发 **FAIL/NOT VERIFIED**，不能用旧混合主表冒充新模型。 |
| 谁在发 ID？ | 同文件 :1922–1932（INSERT devices 后 lastrowid）、:2527–2533（register_device）、:2557–2598（save_device）、:2983（light-pack 直接 INSERT）；`repositories/v2_persistent_device_import.py:560` 亦直接 INSERT。 | 当前多入口依赖同一 SQLite 序列，不是 B216 CONTROL 签发；新模型若仍保留这些写路，可能绕过权威。不能说现有两个登记表同时签发：它们根本尚未建立。 |
| AC/AP 从属 | `repositories/v2_persistent_fit_ap_discovery.py:156–196`：BEGIN IMMEDIATE；校验在役 AC；:182–184 插入普通 devices kind=fit_ap、fit_ap_ac 及旧归属事件；:190–195 MAC/metadata 与 preflight。foundation :2740–2756 检查两端在役类型；静态关系仍指向 devices。 | 旧应用路径有类型核证，但 DDL 不能独立阻止把非 AC 当父、或把 AP 当普通实体。新独立模型未完成。 |
| 类别与退役 | foundation :1378 的 kind CHECK 仅限定集合；:2600–2617 允许编辑路径，仅发现当前 AC/AP 关系时拒绝 kind 变更；:2878–2889 软退役并记录 MAC 退役；旧模型退役不是不可变 class ledger 的证明。 | 新 DEVICE/FIT_AP class 不可变、恰一子表、禁止 ID 复用约束 P0 未实现。 |
| 来源引用 | foundation :1430–1465：source_generations 与 local_device_id→devices；无类别字段。 | 当前证明一个 source/generation 内映射唯一，不证明新 AP 与普通资源的类型边界。 |
| 执行身份 | foundation :1474–1479：tasks.task_id AUTOINCREMENT；:588–594 sessions 自增，source/generation 成对可空；:297–339 admission/history 中裸 device_id/address_id/role。 | task/session 是独立身份域，不能充当 resource_id；旧 schema 不能承载全部新目标。 |
| ID wire | `core/v2_integer_identity.py:4–24` require/encode/decode，SQLite 上限 2^63−1，JSON 安全整数上限 2^53−1，超出用规范十进制串。 | 现有编解码可复用，RESERVE 端须同步检查边界、无溢出及区间完整，不能默许负数/零或把 ID 改成 IP。 |

上述结论没有声称现在发生过重复签发；它们证明新模型的主体约束未实施。

## 2. 唯一身份裁决：D20 的 A 仍成立

B215 ADR `docs/architecture/netconsole-v2/ADR-FIT-AP-ENTITY-AND-EVIDENCE.md:24–30,32–44,46–52` 明确选 A、两业务实体分表、统一签发、不设 AP 地址实体、强类型引用。B216 `FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md:7–12,19–26` 再把签发权威放在 CONTROL。独立裁决如下：

1. **唯一实际签发权威为受信局点谱系 CONTROL authority。** 唯一受保护 lock、writer claim/epoch、HEAD 与独立最新 anchor 单调推进。不允许业务库 AUTOINCREMENT 自行创建 DEVICE/FIT_AP 新 ID，也不允许 import、snapshot 或第二 root 自行授予 continuation。
2. **`resource_identities(resource_id, resource_class)` 作为唯一 Static 身份登记事实表，不作为第二个发号器。** resource_id 由 CONTROL 已承诺范围显式提供；无业务字段，class 仅 DEVICE/FIT_AP、不可变。只有 valid RESERVE→Static witness 的写事务有资格写登记。普通 devices/managed_devices 与 fit_ap_devices/fit_aps 名称可由 ROG 定稿，实际各一张物理业务主表；不同时保留两个同义可写主表。
3. **不再建立独立有序列的 `entity_registry`。** B215 的 resource_identities 已承担 D20-PRE entity_registry 的逻辑角色。若消费者需要这个名称，最多是只读同键视图/衍生 typed reference 查询，绝不能新增 entity_ref_id 或更新 authority。不是同时持有两套分配空间；禁止以裸数字或 operation 猜测实体。
4. 在同一 Static 事务验证资源且恰对应一个子实体；复合 FK 常量 class 防止错类写，两边“每个登记恰一子表/每个实体恰一登记”须在真实数据库提交边界证明，不能只靠 API。禁止类别变更、硬删除登记、重用退役 ID。退役只关闭活动关系而不删除 History/Raw，AC 子型 ID 等于其 DEVICE ID。
5. 范围是 **受信局点谱系内统一资源 ID**，跨局点/两个独立初始化授权可同号，但 ID+lineage/site/native-root 语义不同；不将备份/复制视作合法新局点，也不将全局资源 ID 扩大至普通地址、Task、Session、Radio/WLAN 的局部标识。后者用 typed resource path 与明确父实体/作用域校验。首次签发/转根由 ROG 明确权威注册与撤销。

与 CW W326 `W326_FIT_AP_IMPLEMENTATION_REVIEW.md`（`db899df9e73c3f03cf1c2ca3b152f63d68fd175d`）第3节独立 FIT-AP 自增/可选 registry 的部分存在冲突：实体分表、类型和边界保留；独立实体序列及新增 entity_ref_id 如成为另一个可写发号器则不采纳。D20-PRE 已裁决 A，B215/B216 在此点更明确。CW W328 的精确 Git 证据未在本轮已知本地 W325–W327 引用中发现，不能借 W326 代表 W328；以主线实际合同和源码为依据。

## 3. B216 CONTROL 证据链：必要条件与不可能边界（D）

`FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md:19–26,30–35,37–51,53–66`：

| 层 | 必须绑定的身份与持久证据 | 禁止行为/缺失处理 |
| --- | --- | --- |
| Enrollment | authority_id/lineage_id/site_id、CONTROL 和 anchor 原生卷/文件身份、schema capability、独立授权 | DATA 内同名记录或复制一份 JSON 不能授予权威。hash 仅完整性，不是签名/权限。 |
| HEAD | sequence/previous_head_digest/journal_record_digest/reserved_through/epoch/binding_revision/绑定 DATA 原生根/已发布 Static generation+digest；规范编码排除自摘要 | 不靠文件名最大的 sequence、不靠 max(resource_id) 或 sqlite_sequence 补头；限制整数范围和递增/前驱，截断、分叉、同序异摘要失败关闭。 |
| Independent anchor | (head_sequence,head_digest,epoch,binding_revision,reserved_through) 由 enrollment 固定身份；更新见证包括旧/新锚、候选 HEAD/journal 原生身份与摘要 | 不能取自 DATA，不能与 HEAD 一起无证明重建。单边更新仅精确旧/新值且独占、旧 writer 退出时向前完成，否则 QUARANTINED_READ_ONLY。 |
| RESERVE | scope/epoch/root、稳定意图键、原始输入摘要、first_id/last_id、类别列表、链前序 | 先写并 flush/readback；S2 HEAD+anchor 承诺后全区间永久不复用，即便 Static 失败/未用尾号；S1 未知不得跳过，必须恢复或拒写。 |
| Static witness | reserve_digest、稳定键、逐行 outcome→ID/class/原归属、输入摘要、前后 Static generation/digest、epoch/root | 与实体/登记/归属/意图同事务；未决/已绑定不能偷偷签发；commit 已发生但应答丢失仅恢复原见证。 |
| Publication/FINALIZE | 原 Static 发布凭证、marker/enrollment readback、HEAD/anchor 发布位置、原后3库任务/观察及终态；FINALIZE/ABORT 追加 | S3 已提交未发布不能给新任务使用；ABORT 必须有未提交证明，无歧义 witness，区间烧掉；未知不得误标 ABORT。 |
| Writer claim/REBIND | 原生 root/四库身份、PID+creation stamp、launch、旧进程/后代退出证明、authority lock+root guard、永不复用 epoch、binding_revision、原根撤销/独立授权、静止副本清单摘要 | REBIND/epoch 与所有写提交共用 gate；双根未知即都拒写，不只启动检查；原任务的旧执行证据不能重写成新 epoch。 |

**顺序裁决 PASS（设计）**：S0 封存证据/复核当前 authority 与已决定意图 → S1 写 RESERVE/推进见证 → S2 头与独立锚向前提交并读回 → S3 Static 原子写登记和实体 → S4 真实发布→ S5 事务/终态和 FINALIZE。S2 后永久烧号，不在失败时重领该区间，允许原有意图精确恢复。没有真实 Windows flush/掉电证明，候选不等于已实现。

**整体权威回滚**：若仅旧 DATA/复制 CONTROL 且原生身份与受信最新锚不同，设计要求拒绝。若 CONTROL、HEAD、anchor 和 DATA 整体均在原位置回到内部自洽旧状态，且外部无最新证据，信息论上本地观察不可区分合法旧时刻。B216 第7–12行及 H13（84行）已显式不承诺自动检测；收到操作者报告、可信外部证据或授权撤销才触发拒写与明示恢复。3e86f7144 的边界修正合理。若 ROG 要求抵御这类整体回滚，必须引入真正独立的可信最新状态/外部单调见证或明确不支持并执行授权冻结，不能声称本地 hash chain 防回滚。**本轮没有制造此故障，无已发生重复签发证据。**

## 4. 新增冻结缺口与 P0（逻辑反例 D，非生产已复现）

| 编号 | 尚待解决问题与风险 | 最小实施/验收条件 |
| --- | --- | --- |
| I-P0-01 | B215/216 尚无正式 DDL、registry invariants、Native issuer；现有普通创建、AP discovery、import/light-pack 仍可直接 INSERT。若分表后保留旧写路，出现第二 writer/错类/孤儿登记。 | 一条唯一入口、所有写者审核；提交级排他性/恰一子表/不可变类/非复用、错误时整批回滚；明确业务表无自增。H01/I01/I02/I04。 |
| I-P0-02 | B216 S1/S2 头/独立锚更新的固定编码、原生文件替换身份、durable flush/check/readback、锁顺序未冻结。若 S2 成功未知被当成未签发，旧 lower bound 可重新分配。 | 规范 schema/limits/error、演算连续范围、head/anchor 候选和 witness 一致、每个持久点恢复 H02/H03/H04/H08/H12；不证明不复用则拒写。 |
| I-P0-03 | **普通 DEVICE 操作缺明确稳定意图锚。** B215 :98–104 原 AC task/kind/ordinal 锚天然适用 AC AP 观测；B216 :42 的 S0 假设 Raw/receipt 已封存，但普通 GUI 创建、批量导入、设备替换无 AC Task/Raw。若直接绕过 S0，或每次 retry 临时生成新 key，会重新领号。 | 普通非采集路径要定义独立 durable operation intent（受信 scope、命令/授权或导入清单摘要、不可重复业务 request ID、批次 ordinal、完整 immutable_input digest）；同键换输入拒绝、已成功返回原决定；与 AP 观测同一 authority gate/reservation/witness。不要求伪造设备 Raw。 |
| I-P0-04 | **部分 DATA 原位回滚边界需冻结。** B216 :21 HEAD 记录发布 Static digest，:25 claim 记录四库原生身份，:39 下界只覆盖 resource ID；B215 :100 稳定观察键含原 AC task ID。逻辑场景：若在同一原生 DATA/文件身份内只回退 Tasks/History/Raw 到旧内容且 Static 未改变（普通任务没有 Static 写），仅核对 HEAD/Static 与文件 ID 不能证明后三库证据最新；SQLite tasks 自增可能从旧快照号重复，导致新观察碰撞旧 anchor/错误拒绝或终态/Raw 证据缺失。未证明会重复 resource ID，不能误写成实际缺陷，但与“旧 DATA 防护”威胁边界必须明确。 | 明确此类回滚是否属于设计防护；若属于，需受信 execution/admission/terminal 最新见证或者不可复用 durable execution identity（不改变 resource IDs；原始锚也不能因重新 launch 而变化）、启动任务/Raw/History 对账、所有半旧谱系拒写。未支持则仅授权恢复/明确限制，不允许按当前 task_id/max 或 Static 摘要放行。补 H08 原位部分回退且 Static digest 未变负例；保留并报告真实 Raw，不自动修数据。 |
| I-P0-05 | 双根 REBIND 与各域提交、Current 竞态；无统一 gate 或仅开机检查会让旧 writer 域继续发号/写入。 | 固定 authority+DATA 双锁和每次写 fence；在 gate 内验证 root binding，旧 writer/pid 子树真实退出、REBIND 完整四库/Raw 校验、单写者撤销/发布；H07/H09/H10/H11。 |
| I-P0-06 | 发行/发布见证不完整时，Static 可能已提交但无法核证原 ID；若重跑采集/再发号，证据链或身份断裂。 | S3/S4/S5 同一意图和逐行映射；失联或未知只读，允许原决定恢复、不倒退、不再次 SSH；收据、Static、后三库成功但响应丢失逐点测试 H05/H06。 |
| I-P0-07 | 资源 ID 上限、RESERVE 行类别映射与稳定锚幂等、未知资源/跨来源 type 约束未给正式格式。 | 正整数 1..2^63-1，下界+批大小边界不溢出；每个已承诺 ID 只能在该区间唯一匹配一行；重放对同源、同类、同意图准确；拒绝双子类/错站/错误 AC。H01/I02/T01/T03。 |

P1：明确日志/anchor 容量上限，链归档 checkpoint 的独立授权、历史 retention 与审计可追溯性；现有 `_MAX_CHAIN=256` 是旧 Static ancestor 链实现（不是 B216 HEAD 可无限使用的证据）；不为扩容自行发号或删除原链。Radio/WLAN 局部 key 和 APID 稳定性缺真实样本，保留 UNKNOWN，不强行升格为资源 authority。

## 5. 当前 Native 能力：只作可复用起点（S/T）

| 现有来源 | 已读静态证据 | 未证明 |
| --- | --- | --- |
| `backend/v2_product_abrupt_writer_recovery.py:15–43,55–81,84–116` | Windows OpenProcess/GetProcessTimes/Wait，creation stamp、枚举子进程；固定 CONTROL/DATA root+writer proof 和 consumed 摘要。 | B216 单 authority lock/epoch/完整子进程树、跨根所有写入口阻断、Windows 新模型强退。 |
| `backend/v2_product_static_publication.py:26–36,48–76,108–136,149–183,195–296` | 旧四种 operation publication，create-new/flush 再发布、marker predecessor/successor、pin 原生控制根及四库，原 writer 退出；通过前后摘要及精确见证恢复已提交旧业务。 | 无 resource reservation/head/anchor/witness format。现有 `_OPERATIONS` 不含新签发 kind，不能以旧地址/换机凭证改名作为新合同。 |
| `backend/v2_product_primary_anchor.py:1–7,19–20,117–159,181–220` | 旧 Static forward successor chain，核证当前 receipt、一次不可替换记录、精确 forward proofs；有 256 链长上限。 | 这是已选 site 旧 Static 发布/附加 enrollment 锚，不是独立身份 high-water latest anchor；没有 B216 权威 monotonic 下界或跨根 fencing 承诺。 |
| `tests/test_v2_persistent_collector_lease.py:138`、`tests/test_v2_catalog_successor_rotation.py:155`、`tests/test_v2_product_fit_ap_discovery.py:733` | 旧 guard competing writer、actual writer rotation、旧 AP discovery publication recovery 测试源码存在。 | 本轮未运行且原测试基于旧模型，不足以覆盖 H01–H13、新 authority/registry、多根或原位回退。 |

**当前源码不存在 B215/B216 新身份签发实现；既有 Native 机制不是新模型 PASS 的依据。**

## 6. 实际脱敏数据能够支持什么（E；不重复统计）

D17 数据证据 `d86cf8040734bf9f3c228eec638491f8c60eccb3` 下的 `dot/reports/fifth-phase/d17/D17-DATA-OWNERSHIP-VERIFICATION.md` 已核证杭9 117普通（含3 AC）、683 AP（AC 子数0/189/494）；杭10 76普通（含3 AC）、950 AP（0/0/950）。可验证两业务实体分别落表、同一新资源 ID 空间唯一、已证 AC 父从属、一对多及空 AC 有效；不需要 AP address_id，不需要 AP DHCP/地址周期。9001 一 AP 无 AC 关系、无 site_profile，实际用途 UNKNOWN，不能自动注册/伪造父。两线 AP 无可核证组织/区段、AP 来源绑定或独立管理地址，不能做新模型强制有值条件；AP 直接连接仅在 AC 核证观察提供当次实际 IP 且当前归属/来源/观察 freshness 合法时才可执行。AC 中介采集仅 AC 管理端点属于 DEVICE，AP subject 不拥有 AC address_id。
D18 的未知历史联系、D19 G0/G1 不是生成新的 confirmed 身份授权。没有真实 AC 原始命令/Radio/WLAN 实测完整证据；真实协议与设备关系不证明 CONTROL monotonic high-water、并发抢占、故障恢复、原生文件 ACL 语义。**这些是系统契约与实现必须以隔离负例/Windows Product 证明的性质，不可从静态盘点推出。**

## 7. 源证据摘要（Git blob 实际 SHA-256；完整 commit 与文件路径）

方法：`git show <fixed commit>:<path>` 原始字节，SHA-256；`git grep -n -F` 和行号静态核证；未执行修改及数据库读取。主线以下均为 `3ace2693f1a05231feac9c35976a32c3235f1d89`；路径均相对仓库。

| 路径 | SHA-256 | 等级 |
| --- | --- | --- |
| docs/architecture/netconsole-v2/ADR-FIT-AP-ENTITY-AND-EVIDENCE.md | 8d129cbd230ab5a30b7e512cd6cb11ce730dca5467f3ff50ac1095cb715f5834 | D |
| docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md | e7fffae938899024956f1033df1f0de7392a61dee50f84e71c8eb6ddcb6a843d | D |
| src/netconsole/repositories/v2_integer_foundation.py | f5546fcee4eca16b9e681bc57cf5549a556333995e15b67a4a1ba1d9e758aa39 | S |
| src/netconsole/repositories/v2_persistent_fit_ap_discovery.py | 07c0efa8670c17e6da039e56540cb113d6bc9e24f392c24839e07944a90362f9 | S |
| src/netconsole/backend/v2_product_abrupt_writer_recovery.py | a18492ef46f4126427bb82a0812bf8f3ed76e28957fcdd6b9ceb062a6fcca346 | S |
| src/netconsole/backend/v2_product_static_publication.py | 002fa3f838363bd094fb8964b8482a53746bb721bfaef5636f4a71b7a69f9620 | S |
| src/netconsole/backend/v2_product_primary_anchor.py | 28aff0552603738af992cf1fefe43de0679091ab213a24d873d02c29f0ef70f3 | S |
| src/netconsole/core/v2_integer_identity.py | 22b62d2edc3ddcd0736ddd9e874603b60aac0bed094752e24073e0770c137122 | S |
| tests/test_v2_persistent_collector_lease.py | 08f5db9e4c2bea634bbf003c69b633aea253715fb81c11d08c32bc5247cc3d2b | T |
| tests/test_v2_catalog_successor_rotation.py | 5c9bfa79f663ebd6f463108b003aa67600f21e95ce9345c136dddb02d347b717 | T |
| tests/test_v2_product_fit_ap_discovery.py | 968bc6fc5981c2c56a5babac815fac40b959f3a4d44c7763a1e06a0c853f09e8 | T |
| CW db899df9e73c3f03cf1c2ca3b152f63d68fd175d:W326_FIT_AP_IMPLEMENTATION_REVIEW.md | e7ca3a7240165fda22049e4bba74b47ed027f7f70ff1929029bebe173d9035d9 | D |
| Dot a0a3a741cea7faa374a11d1de2abb6847ddae7bc:dot/reports/d20-pre/D20-PRE-IDENTITY-ARCHITECTURE-DECISION.md | 9d3ec7862549edaebb04bea25be0bf359591b5f39fdfd7367c2fab4479189d30 | D |
| Dot d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/reports/fifth-phase/d17/D17-DATA-OWNERSHIP-VERIFICATION.md | 71759a7ef6de47fd7d74d015ac22d514b49cedddc6af22d7bdaf88488ce3ee0b | E |

**最终裁决：** A 仍成立；B215/B216 设计方向 PASS，权威/恢复合同未冻结、P0 不得跳过。目前 `resource_identities` 只是一项逻辑设计，不存在可运行发号权限；落地后应唯一 Static registry，CONTROL 才是唯一签发者，不要保留另一个有 ID 序列的 entity_registry。B216 的外部触发边界合理但不等于防住所有 CTRL/anchor 回滚；旧 DATA 部分回滚和普通设备 intent 等缺口须 ROG 冻结。新模型 Product 不具备当前验收前提，Windows Native 故障点、双根拒写、旧写者门禁及四库证据恢复仍 NOT VERIFIED。D21 不重建、不改生产、不宣布 G2。

## 最新远端增量提示（收口时复核）

实际 nc-v2 更新至 `4bde678191d2451ed9ec055d6448d7e710719b84`；相比本报告固定源码 `3ace2693f1a05231feac9c35976a32c3235f1d89` 仅 B216 合同新增首期同根设计（+62/-6，最新 blob SHA-256 `5c4e823c2e010f01e808decee75da6c238b910234f874a6ff3324e150e969b5f`）。生产源码与测试资产不变。本报告中此前的跨根 REBIND 合法写入和 S2 后可重试 S3 为旧宽范围候选，首期以后者第7节为准：**跨根拒写，S1 完整 U 即不可撤回，S2 头锚一致才允许原活 writer 用号；恢复时未有 Static 提交且精确前态只 ABORTED_BURNED，不自动重做 S3；RESERVE/RESULT/EPOCH U 必须在头推进后分别核证业务状态。** 具体增量及首期 F01–F05 详见 [总裁决](D21_EXECUTIVE_SUMMARY.md) 与 [ROG 阻塞](D21_ROG_BLOCKERS.md)。仍为设计候选、无运行证据。
