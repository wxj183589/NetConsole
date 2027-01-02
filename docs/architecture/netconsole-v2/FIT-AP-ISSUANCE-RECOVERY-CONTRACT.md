# B216：FIT-AP 实施前签发与恢复合同候选

状态：**PROPOSED / 待独审，未冻结实施**。基线 `9a9e33079ef9d1cff5f2c6834a4f41654e63b0b2`。
首期收口：B217 基线 `3ace2693f1a05231feac9c35976a32c3235f1d89`，仅支持同根单写者；第 7 节为首期的顺序及故障判据，优先于前文宽范围候选。跨根 REBIND 不支持写入。
本文细化 [B215 ADR](ADR-FIT-AP-ENTITY-AND-EVIDENCE.md#22-签发高水位与恢复)，仅设计，无 DDL、代码、建库、VLAB 或数据根操作授权。
实体分表、局点统一整数签发、AP IP 仅观测、不设 AP address_id/租约/地址期/successor 和普通设备地址不变等边界保持不变。

## 1. 权威与威胁边界

1. 唯一 CONTROL authority 在同一受信局点谱系中签发 DEVICE/FIT_AP 资源 ID 与 writer epoch；业务库不能自己创造 ID，历史/导入包不能授予签发权。
2. CONTROL 不是任意可复制的 JSON。使用既有 Native 私有目录/句柄/ACL核证思路，固定 CONTROL、DATA 根及各文件的原生 volume/file identity；拒绝别名、替换、链接和越界。摘要只证明内容，不是签名或写授权。
3. 原 writer 的 PID+creation stamp、后代退出证明与独占原生 guard 均须核证；超时、心跳缺失、PID不存在的未经核证推测不能代替退出证明。当前 [退出核证](../../../src/netconsole/backend/v2_product_abrupt_writer_recovery.py#L15)是复用起点，不是新合同已经实现。
4. 防护范围为正常受管进程、意外强退、旧 DATA 副本/快照和未经重新授权的复制 CONTROL。若整个受信 CONTROL 及其独立最新锚在原位置同时回滚为内部自洽的旧状态，且没有外部信号，单靠本地文件链无法区分合法旧时刻，属于**本地自动防护范围之外**；不承诺自动检测、自动拒写或自动进入恢复。只有收到操作者报告、可信外部证据或授权撤销后，才要求拒写并进入显式信任恢复，撤销旧授权、独立确认最新锚及重新授权；不能把未实现的外部单调硬件计数器说成已有保证。

## 2. 记录字段与相互核证

以下是逻辑字段表，不是存储 DDL。所有记录采用有界规范编码、明确新 kind/schema、拒绝未知/重复/缺失字段和非规范 ID。精确字节布局、上限、错误码及平台 flush primitive 是实施切片的共同验收输入，不允许各线自定义。

| 记录 | 必需字段 | 不变量 |
| --- | --- | --- |
| Authority enrollment | authority_id、lineage_id、site_id、CONTROL native identity、anchor native identity、schema capability | 首次独立授权固定；DATA 内同名记录不能覆盖此权威 |
| 最新签发头 HEAD | authority/lineage/site、head_sequence、previous_head_digest、journal_record_digest、reserved_through、writer_epoch、binding_revision、bound_DATA_root_identity、published_static_generation/digest、head_payload_digest | 唯一当前头；sequence/epoch/下界单调，不从扫描所得最大号自动补头；自身摘要不自引用，按规范排除 digest 字段 |
| 预留记录 RESERVE | authority/lineage/site、sequence、previous_digest、epoch、writer_identity、root_binding、stable_decision_anchor、immutable_input_digest、first_id、last_id、resource_class 清单 | 分配范围连续且在前头 reserved_through 之后；原观察锚不可因 receipt/parser 版本改变再预留 |
| Static 提交见证 | reserve_digest、stable_decision_anchor、原输入摘要、逐行 outcome→ID/class/归属映射、前/后 Static generation/digest、epoch、root binding | 与实体、归属和 intent 映射同一 Static 事务；未决/已有绑定行不伪造新分配 |
| FINALIZE / ABORT | reserve_digest、结果类型、Static witness_digest（成功时）、publication_digest（成功时）、burned range（中止时） | 只追加；不改变已预留下界；未知结果不能记 ABORT 后重新复用 |
| Writer claim | authority/lineage/site、epoch、binding_revision、root及四库 native identities、launch_id、pid/creation_stamp、前 writer 退出凭证、claim_digest | 必须同时持 authority lock 与该根 guard，不能只持 DATA 锁；全部写入口检查同一 claim |
| 转根凭证 REBIND | 原/新 root及四库 native identities、前/后 binding_revision及epoch、原静止副本清单摘要、reserved_through、已核证 Static摘要、撤销旧 writer/根证明、独立操作者授权 | 仅停止维护操作，不能由复制件自行生成；保留旧根历史读，不给双根写权 |

### 2.1 独立最新锚

enrollment 固定的独立 anchor 保存最新 `(head_sequence, head_digest, epoch, binding_revision, reserved_through)`，与可替换 HEAD/归档 journal 分开固定。更新必须有恢复见证：旧锚、候选新锚、候选 HEAD/journal 的原生身份和摘要。它不是 DATA 内高水位，也不能从 DATA 重建。

- anchor 与 HEAD 一致且链完整才有可写准入；只挑目录里 sequence 最大的文件不构成核证。
- 单边更新中断只能在唯一恢复者持 authority lock、原 writer 已退出、更新见证完整且旧/新值精确吻合时向前完成；不得向后修复。
- HEAD/anchor 均缺失、内容冲突、见证不全、截断、未知版本或原生身份变化：保留证据、拒绝可写启动。不能自动初始化为零，也不能删除坏文件重建。
- 独立 anchor 的原子更新、身份连续性与发布见证必须由 Windows 原生故障注入证明；现有 [CREATE_NEW/flush/readback](../../../src/netconsole/backend/v2_product_static_publication.py#L60)只提供可复用原语，不单独提供反回滚能力。

## 3. 持久化与烧号顺序

每次只允许一个 authority writer 修改头；同一批次串行预留，禁止第二线程以缓存头并发签发。预留下界仅覆盖资源实体 ID，不改变普通 address_id/Task/Session 独立合同。

| 步骤 | 持久动作与放行条件 | 此时崩溃 |
| --- | --- | --- |
| S0 核证 | 持 authority lock 与根 guard，检查 HEAD/anchor/链、claim/epoch及原观察稳定锚；Raw/receipt 已封存核证 | 不发号；已有决定直接核证读回，输入冲突拒绝 |
| S1 准备 | CREATE_NEW 写 RESERVE 与头推进见证 U，flush、按原句柄及重开身份读回；不得外发候选号或写实体 | 首期完整 U 持久核证后区间不可撤回，按 7.2 向前烧入或拒写，不根据调用方未收到响应回退 |
| S2 放行预留 | 发布候选 HEAD 与独立 anchor 向前更新并核证一致；reserved_through 已覆盖整个区间 | 整段保持不可复用，包括未用尾号；首期无 Static 提交时按 7.3 中止烧号，不自动重做 S3 |
| S3 Static 事务 | 重新核证 claim/epoch，提交类别登记、实体、归属、稳定锚决定与见证；提交前保留新 Static 发布凭证 | 回滚则不外发实体；区间仍烧号。提交已发生但应答丢失先核证同一见证，不再次预留 |
| S4 发布 | 原 Native Static 发布流程向前完成 marker/enrollment，并读回原 intent→ID 与准确快照；推进 HEAD/anchor的已发布位置 | 无发布证据不准入新实体采集或有效 Current；只恢复原发布，不重新创建实体 |
| S5 完成 | 后三库按原任务/观察核证提交，追加 FINALIZE；所有无替换记录flush/readback完成后响应 | 重复请求核对原决定/终态并返回；不因后来Current变化再次签发 |
| SA 中止 | 仅在事务未提交可证实、无冲突 Static witness且原writer已退出时追加ABORT；保持reserved_through | 原始Raw及意图保留；中止不回收区间，不伪造成功终态 |

未获得S2完整成功回执时不可使用候选号；存在S1完整 U 但S2结果不明时，恢复必须先完成/拒绝头推进，不能跳过不明区间签发。首期从完整 U 持久核证起区间不可撤回，S2只放行原活写者使用，不是首个不可撤回点；unused/abort区间永久burned。新实体 ID 仅在S4后可对外作为可操作实体返回，S3内部见证不授予新任务权限。

## 4. 写者与跨根状态转换

逻辑状态由持久证据推导，不靠一个可改写 status 字符串授予权限：

`READ_ONLY → CLAIM_PENDING → ACTIVE → RESERVE_PENDING → RESERVED → STATIC_COMMITTED → PUBLISHED → FINALIZED`

任一步可观测异常进入 `RECOVERY_REQUIRED`；可核证坏证/分裂权威进入 `QUARANTINED_READ_ONLY`。这不包含第 1 节所述无外部信号且本地不可区分的整体回滚。原写者合法仍在时只允许它继续原意图；其他进程不得以恢复名义接管。`ABORTED_BURNED` 只结束原预留，不降低高水位。

- 正常停止：停止新接纳、排空、完成/保留不明意图、持久关闭证明，再释放根guard及authority lock。关闭证明不自动给另一根授权。
- 同根接管：独占两把锁，核证旧进程及子进程退出、锚/头一致和原根身份后，以受保护更新推进epoch并发布新claim；重启不能复用旧claim。
- 跨根副本：新root identity与HEAD绑定不同，一律只读拒写；复制HEAD/anchor文件还会与enrollment固定native identity不符，不能自授权。
- 转根：首期一律不支持 REBIND 写入；收到转根请求或发现 root binding 变化就拒绝，既有副本只读，不生成新 claim。表中 REBIND 字段仅为未来候选，不是可用能力；未来须独立审查授权切换协议，不自动回切。
- 旧writer fencing不能仅开机检查：分配、Static提交、发布、后三库Current/终态写入在共用authority gate内核对当前claim。REBIND/epoch推进与这些提交互斥；锁丢失/未知结果后停止新写入。仅比较DATA内epoch字段不足以围栏旧副本。
- ABA/PID复用：比较PID与creation stamp及原生claim/文件身份；同路径新目录不是原根，曾用epoch不重新生效。恢复不能修改原Task、Raw receipt中的旧epoch/目标来迎合新claim。

## 5. 可验证正负例（全部 NOT RUN）

| ID | 注入窗口/输入 | 必须验证 |
| --- | --- | --- |
| H01 | DEVICE/AP交错及并发签发 | 唯一序列、类别恰一，已承诺范围不重用；普通地址合同不变 |
| H02 | S1写前/写半/flush后/rename后/HEAD前强退 | 未证成功不发候选号；残缺文件不授权，完整未决记录先恢复/烧号；无重复ID |
| H03 | HEAD更新后anchor前，anchor更新后应答前强退 | 更新见证只准向前完成；无完整见证只读，不根据文件名取最大头 |
| H04 | S2后Static前强退/事务失败 | 首期恢复按 7.3 核证后中止烧号，不自动重做实体；未知状态拒写，不回退下界 |
| H05 | S3提交后S4前，S4后S5前，FINALIZE后应答前强退 | 原稳定锚→同一ID/class/归属；发布/后三库仅一次，Raw不变，无二次SSH |
| H06 | 同原观察换receipt/parser/目标版本另建意图 | 不绕过稳定锚；冲突拒绝，新派生解释不重新领号 |
| H07 | 活writer仍在、creation stamp不符、未退出子进程 | 接管拒绝；无epoch推进/槽位误释放/Current覆盖 |
| H08 | 旧DATA快照只调高max(id)或sqlite_sequence | 不能证明HEAD的Static发布谱系，拒绝写；不以数值较大视为有效 |
| H09 | 第二根复制DATA+HEAD+anchor，或同路径替换根 | native binding不符拒写；原根不受影响；不自动重新enroll |
| H10 | 首期请求 REBIND、复制根请求新 claim 或旧 writer 使用旧 epoch 提交 | REBIND 在任何变更前拒绝，新根无写权限；同根旧 epoch 提交拒绝，无 binding_revision/根身份变更 |
| H11 | 同根新claim后回放旧合法任务；随后改派/退役/新Current | 原目标History可核证保留；旧claim不再写当前，较新Current零覆盖 |
| H12 | anchor/HEAD/journal缺失、截断、未知kind、分叉、同sequence异hash | 失败关闭，保留故障对象；不清理/重建/猜最大值 |
| H13 | 原位置整体回滚CONTROL及anchor为自洽旧状态；分别无外部信号及收到操作者报告/可信外部证据/授权撤销 | 无信号情形在本地自动防护范围外，不验收自动检测/拒写/进入恢复；收到上述外部触发后须拒写并显式恢复，未获独立重新授权不得可写 |

每例对账：CONTROL头/锚/预留/epoch、Static类别及实体/映射/发布见证、Tasks/Session、History、Dynamic Current和Raw/receipt原字节摘要。除非输入本身要求新采集，恢复期间连接数必须为零；重复恢复的ID/事实/终态计数保持不变。验证独占句柄释放和普通设备/其他局点不受影响，不只断言返回码。

## 6. 冻结与实施门禁

本候选给出状态及必要字段，不宣称实现已有独立可信最新锚或跨根围栏。冻结前需独审确认：字段规范编码/上下限、每个原生文件的创建与替换身份规则、HEAD/anchor更新见证格式与Windows持久性原语、异常错误/只读能力，以及gate与跨库事务的锁顺序/死锁处理。必须证明掉电/强退范围，未模拟的磁盘/硬件掉电不能写成已验。

签收后先独立TEST/VLAB实现签发与恢复原型，再核Schema/索引/完整性/快照往返、类型目标及消费者。C/D不提前改生产消费者；合入此文也不批准建库、迁移、重建数据根或授予G2/Windows/Product验收。

## 7. B217 首期：同根单写者的确定顺序（PROPOSED）

### 7.1 持锁、头推进与不可撤回点

- 进程生命周期按 `authority exclusive lock → 原 DATA root exclusive guard` 取得双锁；锁竞争直接拒绝接管，不持部分锁等待另一 writer。核证原进程/子进程退出后才可同根接管。双锁持有至停止接纳、全部提交/恢复停止并持久关闭证明后，逆序释放。首期禁止运行中改绑根。
- 单次操作按 `进程内 authority gate → site transaction gate → 数据库事务` 取得；禁止反向取锁或从数据库事务内等待 authority gate。任何路径若无法按序取得，回滚/释放本操作，不推进头。读取使用现有只读范围，不把读租约升级成写权。
- gate 从读取当前 claim/epoch/生命周期 revision 起，覆盖相应 HEAD/anchor 推进、Static COMMIT、Static 发布或 Tasks+History+Dynamic COMMIT 及其核证读回；完成该提交点才释放。跨阶段可释放 gate，但下阶段必须重新核证原意图和当前 claim/revision；不能把前阶段核验缓存当授权。接管推进 epoch 也持同 gate，旧 claim 不能越过提交窗口。
- 每次头推进仅允许一个 pending 更新见证 U：包含旧头/锚精确值与身份、候选头/锚值、RESERVE/结果记录摘要及候选文件身份。先 CREATE_NEW 完整写记录及 U、flush、重开核证，再发布任何 HEAD 变化；同时禁止另一预留或新接纳使用此区间。
- 顺序固定为 `U 已持久核证 → HEAD 新值持久核证 → anchor 新值持久核证 → 两者精确一致`。**U 完整持久核证即为本区间不可撤回点**：即使 HEAD 尚旧、调用方未获应答，恢复也只能将该区间向前烧入高水位或拒写，不得丢弃 U 后重用号码。可用号码的放行点仍为 S2 头/锚一致，不提前写实体或外发候选号。
- U 缺失且头/锚仍旧、无完整 RESERVE/候选对象：视为未开始。发现完整 RESERVE 却无 U、残缺候选或不明发布痕迹不能证明未开始，首期拒写，不自动回收或猜测烧号范围。
- 原生持久写、原子发布和文件身份连续性须由实现提供可验证原语；无法证明 flush/重开身份或更新授权时按拒写处理。此顺序不承诺磁盘/硬件掉电保证，未验平台不能宣称支持写入。

### 7.2 每个中断状态的唯一动作

恢复先持双锁及 gate、证明原 writer 退出并核对同根原生身份。表中的“继续”仅允许核证恢复者执行原意图，不准重新连接设备；原 writer 尚活时不接管。每一步恢复再中断仍按同表，不能以次数放宽证据。

恢复分两层：先按 U 的明确类型核证并完成头推进，再**必须**进入该类型的业务核证，头/锚一致不表示原意图已结束。RESERVE-U 转入下表 S2/S3 判据，无 Static 提交时继续按 7.3 中止烧号；RESULT-U 核证对应 ABORT/FINALIZE 原终结记录及完整前提；EPOCH-U 核证同根新 claim/旧 writer 退出及 epoch。未知类型或类型与所引用记录不符拒写，不套用 RESERVE 语义。

| 可核证持久状态 | 唯一动作 / 拒写结果 |
| --- | --- |
| 旧 HEAD=旧 anchor，无 U、无 RESERVE/候选痕迹 | 原预留未开始，可从该旧头创建新操作；无已签发区间可回收 |
| 候选/RESERVE/U 残缺、U 缺失但存在完整 RESERVE、身份或摘要不符 | 拒写并保留现场；不扫描最大 ID、不删除痕迹后重试 |
| 类型及关联记录已核证的完整 U，两者均旧 | 只按该 U 推进 HEAD，再推进 anchor；完成头推进后按上段转入对应类型业务核证，不结束整个恢复 |
| 类型及关联记录已核证的完整 U，HEAD 新/anchor 旧 | 只推进 anchor 至 U 新值并核证一致，然后转入对应类型业务核证；禁止第二次预留 |
| 类型及关联记录已核证的完整 U，HEAD 新/anchor 新，完成应答丢失 | 头推进已完成，不重做头更新；仍必须转入对应类型业务核证，不以读回头值代替意图终结 |
| HEAD 旧/anchor 新、超出 U 的值、分叉、缺 U 的不一致 | 不属于允许写序，拒写；不能倒退 anchor 或按较大者修复 |
| S2 完成，无 Static 见证且 Static 精确等于 U 关联的原快照 | 不自动重做 S3；按 7.3 追加 ABORTED_BURNED，重新业务决策需显式新操作且不能复用该区间 |
| S3 COMMIT 结果不明 | 原生重开确认无活 journal，核对完整前/后快照与同事务见证；精确前态按上一行，精确后态只补 S4；其他状态拒写，不 ABORT |
| S3 后态及原见证完整，S4 未确认 | 只补原 Static 发布和对应头推进；不重新分配、不外发未发布实体 |
| S4 已核证，后三库未提交或结果不明 | 核对原目标/来源双栏/行清单和终态；精确未提交时补一次后三库，精确已提交只读回；冲突拒写。旧归属/退役或较新 Current 时仅允许原 History，不晋升 Current |
| 后三库已提交，FINALIZE/应答丢失 | 逐项核证后补同一 FINALIZE 或读回已有 FINALIZE；不要求 Current 仍等于旧值 |
| ABORT 或 FINALIZE 记录已写但结果头推进中断 | 复用原 RESULT-U 完成头推进，再核证原终结记录及全部前提，精确一致才返回该终结结果；不得生成另一种结果 |

同根 epoch 接管也使用先持久 U、HEAD→anchor 的向前顺序；在双锁内未完成 epoch/claim 核证前，新进程不得写业务。旧 claim 与新 epoch 不同即拒绝，根 identity 改变首期无可恢复写路径。

### 7.3 ABORT 的充要准入与终结互斥

首期仅恢复者可记 ABORTED_BURNED，且必须同时满足：旧 writer及后代已核证退出；同根独占双锁；S2已完成（必要时先完成原 U）；无 FINALIZE/ABORT冲突；原 Static 可完整核证为原快照、没有该 reserve 的提交见证/实体/决定；无对应已发布 Static或后三库成功终态。检查与 ABORT 记录、结果 U、HEAD/anchor 推进在同一 gate 内完成。

“查不到一行”、调用超时、SQL报错或客户端取消不构成未提交证明。任何未知或矛盾证据拒写，不准 ABORT。活 writer 自身失败只回滚并保留 RECOVERY_REQUIRED、停止该批新写，待退出后走上述唯一恢复路径。

每个 reserve 只有一个确定结果：FINALIZE 或 ABORTED_BURNED。同种结果重试需全部字段一致；异种结果或同种异内容为冲突，拒写。ABORT 永久保留区间及原稳定观察锚的中止决定，不能把同观察换 receipt/parser/意图当作新发现再次签发；后续重新核证必须走另行批准的显式裁决能力，首期不提供此能力。已提交 Static 只能恢复发布/完成，不允许 ABORT 删除实体。所有中止均不减少 reserved_through。

### 7.4 首期新增强退验收（全部 NOT RUN）

| ID | 注入点 | 必须锁定的结果 |
| --- | --- | --- |
| F01 | 分别对 RESERVE-U/RESULT-U/EPOCH-U，在flush/重开、HEAD/anchor发布前后强退；含S2后S3前 | 头推进后必须分流业务核证：RESERVE无Static提交按7.3中止烧号，RESULT核原终态，EPOCH核claim；不得只读回头就结束。完整预留U后区间不复用，半记录/错类型拒写 |
| F02 | 持 gate 核 claim 后、每个 COMMIT/发布前暂停并尝试同根接管 | 接管不能穿过双锁/gate；旧 claim 不能在新 epoch 后提交，锁序无反转 |
| F03 | 原快照缺行但摘要不同、缺见证但实体已存在、后三库先有终态 | 均不得 ABORT；拒写保留，不能凭单表 absence 判回滚 |
| F04 | ABORT/FINALIZE各自结果记录后头更新前强退，重复/交叉终结 | RESULT-U头更新完成后仍核终结前提；同种精确恢复只一次，异种/异内容拒写；烧号及原决定不变 |
| F05 | REBIND请求、新根复制、同路径替换根 | 修改 HEAD/anchor/claim/数据库前拒写，不推进binding_revision、不自动enroll |

上述是首期实施候选的判据，不是已实现状态。原生 U/HEAD/anchor 的固定版本与替换身份验证、锁覆盖全部写入口的消费者清单及故障注入结果必须独审后才可冻结；不凭文档或内存模拟授予生产/Windows/VLAB验收。
