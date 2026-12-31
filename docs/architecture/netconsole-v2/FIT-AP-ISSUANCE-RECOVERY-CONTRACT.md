# B216：FIT-AP 实施前签发与恢复合同候选

状态：**PROPOSED / 待独审，未冻结实施**。基线 `9a9e33079ef9d1cff5f2c6834a4f41654e63b0b2`。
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
| S1 准备 | CREATE_NEW 写 RESERVE 与头推进见证，flush、按原句柄及重开身份读回；不得外发候选号或写实体 | 无法证明记录未被采纳则按保守烧号恢复，不根据调用方未收到响应回退 |
| S2 承诺预留 | 发布候选 HEAD 与独立 anchor 向前更新并核证一致；reserved_through 已覆盖整个区间 | 此后整段不可复用，包括未用尾号；恢复可继续原意图或明确烧号 |
| S3 Static 事务 | 重新核证 claim/epoch，提交类别登记、实体、归属、稳定锚决定与见证；提交前保留新 Static 发布凭证 | 回滚则不外发实体；区间仍烧号。提交已发生但应答丢失先核证同一见证，不再次预留 |
| S4 发布 | 原 Native Static 发布流程向前完成 marker/enrollment，并读回原 intent→ID 与准确快照；推进 HEAD/anchor的已发布位置 | 无发布证据不准入新实体采集或有效 Current；只恢复原发布，不重新创建实体 |
| S5 完成 | 后三库按原任务/观察核证提交，追加 FINALIZE；所有无替换记录flush/readback完成后响应 | 重复请求核对原决定/终态并返回；不因后来Current变化再次签发 |
| SA 中止 | 仅在事务未提交可证实、无冲突 Static witness且原writer已退出时追加ABORT；保持reserved_through | 原始Raw及意图保留；中止不回收区间，不伪造成功终态 |

未获得S2完整成功回执时不可使用候选号；存在S1完整记录但S2结果不明时，恢复必须先完成/拒绝头推进，再决定是否继续，不能跳过不明区间签发。S2后的unused/abort区间是永久burned；业务错误不是回收理由。新实体 ID 仅在S4后可对外作为可操作实体返回，S3内部见证不授予新任务权限。

## 4. 写者与跨根状态转换

逻辑状态由持久证据推导，不靠一个可改写 status 字符串授予权限：

`READ_ONLY → CLAIM_PENDING → ACTIVE → RESERVE_PENDING → RESERVED → STATIC_COMMITTED → PUBLISHED → FINALIZED`

任一步可观测异常进入 `RECOVERY_REQUIRED`；可核证坏证/分裂权威进入 `QUARANTINED_READ_ONLY`。这不包含第 1 节所述无外部信号且本地不可区分的整体回滚。原写者合法仍在时只允许它继续原意图；其他进程不得以恢复名义接管。`ABORTED_BURNED` 只结束原预留，不降低高水位。

- 正常停止：停止新接纳、排空、完成/保留不明意图、持久关闭证明，再释放根guard及authority lock。关闭证明不自动给另一根授权。
- 同根接管：独占两把锁，核证旧进程及子进程退出、锚/头一致和原根身份后，以受保护更新推进epoch并发布新claim；重启不能复用旧claim。
- 跨根副本：新root identity与HEAD绑定不同，一律只读拒写；复制HEAD/anchor文件还会与enrollment固定native identity不符，不能自授权。
- 合法转根：必须显式停止维护与独立授权REBIND，证明完整四库/Raw副本一致、旧writer退出且旧根撤销，再持久推进binding_revision和epoch、绑定新根。失败保留两根并拒绝双写，不自动回切。
- 旧writer fencing不能仅开机检查：分配、Static提交、发布、后三库Current/终态写入在共用authority gate内核对当前claim。REBIND/epoch推进与这些提交互斥；锁丢失/未知结果后停止新写入。仅比较DATA内epoch字段不足以围栏旧副本。
- ABA/PID复用：比较PID与creation stamp及原生claim/文件身份；同路径新目录不是原根，曾用epoch不重新生效。恢复不能修改原Task、Raw receipt中的旧epoch/目标来迎合新claim。

## 5. 可验证正负例（全部 NOT RUN）

| ID | 注入窗口/输入 | 必须验证 |
| --- | --- | --- |
| H01 | DEVICE/AP交错及并发签发 | 唯一序列、类别恰一，已承诺范围不重用；普通地址合同不变 |
| H02 | S1写前/写半/flush后/rename后/HEAD前强退 | 未证成功不发候选号；残缺文件不授权，完整未决记录先恢复/烧号；无重复ID |
| H03 | HEAD更新后anchor前，anchor更新后应答前强退 | 更新见证只准向前完成；无完整见证只读，不根据文件名取最大头 |
| H04 | S2后Static前强退/事务失败 | 区间永久burned或原意图继续；不回退下界；无悬空confirmed实体 |
| H05 | S3提交后S4前，S4后S5前，FINALIZE后应答前强退 | 原稳定锚→同一ID/class/归属；发布/后三库仅一次，Raw不变，无二次SSH |
| H06 | 同原观察换receipt/parser/目标版本另建意图 | 不绕过稳定锚；冲突拒绝，新派生解释不重新领号 |
| H07 | 活writer仍在、creation stamp不符、未退出子进程 | 接管拒绝；无epoch推进/槽位误释放/Current覆盖 |
| H08 | 旧DATA快照只调高max(id)或sqlite_sequence | 不能证明HEAD的Static发布谱系，拒绝写；不以数值较大视为有效 |
| H09 | 第二根复制DATA+HEAD+anchor，或同路径替换根 | native binding不符拒写；原根不受影响；不自动重新enroll |
| H10 | REBIND中每次flush/发布点强退，旧writer尝试提交 | 至多一根可写；结果不明两根只读；旧epoch所有提交受gate拒绝 |
| H11 | 同根新claim后回放旧合法任务；随后改派/退役/新Current | 原目标History可核证保留；旧claim不再写当前，较新Current零覆盖 |
| H12 | anchor/HEAD/journal缺失、截断、未知kind、分叉、同sequence异hash | 失败关闭，保留故障对象；不清理/重建/猜最大值 |
| H13 | 原位置整体回滚CONTROL及anchor为自洽旧状态；分别无外部信号及收到操作者报告/可信外部证据/授权撤销 | 无信号情形在本地自动防护范围外，不验收自动检测/拒写/进入恢复；收到上述外部触发后须拒写并显式恢复，未获独立重新授权不得可写 |

每例对账：CONTROL头/锚/预留/epoch、Static类别及实体/映射/发布见证、Tasks/Session、History、Dynamic Current和Raw/receipt原字节摘要。除非输入本身要求新采集，恢复期间连接数必须为零；重复恢复的ID/事实/终态计数保持不变。验证独占句柄释放和普通设备/其他局点不受影响，不只断言返回码。

## 6. 冻结与实施门禁

本候选给出状态及必要字段，不宣称实现已有独立可信最新锚或跨根围栏。冻结前需独审确认：字段规范编码/上下限、每个原生文件的创建与替换身份规则、HEAD/anchor更新见证格式与Windows持久性原语、异常错误/只读能力，以及gate与跨库事务的锁顺序/死锁处理。必须证明掉电/强退范围，未模拟的磁盘/硬件掉电不能写成已验。

签收后先独立TEST/VLAB实现签发与恢复原型，再核Schema/索引/完整性/快照往返、类型目标及消费者。C/D不提前改生产消费者；合入此文也不批准建库、迁移、重建数据根或授予G2/Windows/Product验收。
