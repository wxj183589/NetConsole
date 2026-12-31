# D21｜第七阶段独立核证总裁决

日期：2026-12-31（UTC+08）。范围：真实数据证据、FIT-AP 身份、四库引用、Raw-first 与恢复安全、Golden 适配。**不是新 Schema 上线，也不是 Product 验收。**

## 1. 版本和证据等级

指定审计基线和首次 GitHub nc-v2 实际 HEAD 均为 `3ace2693f1a05231feac9c35976a32c3235f1d89`，无差异。前一轮 D20-PRE HEAD `cc3063967381ad9603ef76c0c6391deb5fa0f115` 至本轮新增 7 个提交、18 个文件（879 insertions/13 deletions）。仅一处生产文件变化：9a9e33079ef9d1cff5f2c6834a4f41654e63b0b2 恢复普通 AC 单任务 exact stop 的 parked drain；不是身份架构的实现。

| 提交 | 核对范围 | 等级 |
|---|---|---|
| 312d6d36e3033c8c01740031d2470370fc11681c / 04704902ec5aa70768ad56669e69c1fc6ee5d76c | B215 ADR 与签发/Current 冻结修正，设计文档 | DESIGN |
| d807c1d7b4d472c8ed2bac41766a541e3d354bd9 / 3e86f714403196f1b0ea0379e9639756e2ec16fe | B216 HEAD/anchor/epoch/预留及整体回滚威胁边界，设计文档 | DESIGN |
| 87701676dc631a08fc31e0f2f16af821185715e5 | 5 个 D19 G0 fixture 测试 | TEST_ASSET |
| 9a9e33079ef9d1cff5f2c6834a4f41654e63b0b2 | AC exact stop drain 现有实现及测试资产 | CODE/TEST_ASSET |
| 3ace2693f1a05231feac9c35976a32c3235f1d89 | 2 个 D18 G1 语义 fixture 测试 | TEST_ASSET |

证据等级：DESIGN=提交中的候选设计；CODE=固定 Git blob 源码路径和行；TEST_ASSET=现有夹具/测试代码、未执行不计 PASS；VERIFIED_BYTES=独立逐 blob SHA-256 核对；REAL_PRIOR=先前核证的真实脱敏数据（本轮未访问原始文件）；PRODUCT/WINDOWS=必须由 ROG 提供实际运行证明，本轮均 NOT VERIFIED。

CW W314–W318 `2567dab5b56ea22057e2e671db7f268cc8844db9`、W319–W324 `6dd4423722c6bed8072df85cca43562eaee1deca`、W325–W327 `db899df9e73c3f03cf1c2ca3b152f63d68fd175d` 是可定位的设计/审计参考。W328 单独 commit/分支未从 GitHub 通配 refs 与本地已知日志找到，不把未取得正文计作本轮核证。以最新正式源码和 ADR 内容为准。

## 2. 十项最终裁决

| 问题 | 状态与答案 | 证据/验证方法（固定 Git SHA，见末尾字节指纹） |
|---|---|---|
| 1. D20 推荐是否成立？ | **PASS（设计方向）**。A 统一局点谱系内整数分配，普通/FIT-AP 独立业务实体、typed target 受控验证。B215 明确接受；B216 细化唯一 CONTROL。 | B215 ADR L22–44；D20-PRE identity decision；git show/逐行对照 DESIGN |
| 2. B215/B216 是否有真实数据不能支撑的假设？ | **PARTIAL**。完整 AC/Radios/WLAN 必需命令回执、历史归属/稳定资源键、captured IP freshness、跨源绑定、原传输字节和 CONTROL 耐久性都不能由静态快照、D18/G0/G1证明。普通设备登记也不总有原 AC Task/Raw 锚。 | ADR L46–86, L98–127；B216 L14–51；D17/D18/D19 固定证据与现有数据适配报告；DESIGN+REAL_PRIOR |
| 3. resource_identities 能否唯一签发？ | **PARTIAL**。唯一 Static 资源身份/class 登记，不能自主发号；唯一实际发号权是经授权 CONTROL authority，业务表与 ledger 同一事务登记。当前此表和 CONTROL 发号契约尚未落地。 | ADR L24–30 与 B216 L7–12,L14–51；git grep src/netconsole 无该表 DDL/分配代码；现有 foundation L1375–1398；CODE+DESIGN |
| 4. 是否保留 entity_registry？ | **PASS（设计裁决）**。不额外创建第二登记/序列。它是 D20 概念名，由 resource_identities 兑现；确需旧名查询只准使用同 ID、同类别的只读派生视图/别名，不可另生 ID，不复制业务属性。 | ADR L24–30；CW W326 §3.3；D20-PRE identity decision；DESIGN |
| 5. 四库引用是否调整？ | **BLOCKED（新契约尚未实装）**。当前通用设备、地址、role、源代次混用；普通 DEVICE_ENDPOINT、FIT_AP_OBSERVED_TARGET、SITE_SCOPE 明确分型。AC collector 与 AP subject、execution/observation 来源/代次必须分栏，历史保留原 owner，site SYSLOG 合法空目标。 | foundation L297–339,L619–631,L1375–1447；v2_persistent_fit_ap_target.py L12–63；ADR L54–77；四库矩阵；CODE+DESIGN |
| 6. 能否进入 FIT-AP 新 Schema Product 验收？ | **BLOCKED**。当前 API/表仍依赖 devices.kind='fit_ap'；B215/B216 只为 PROPOSED；独立 DDL 与 CONTROL/writer gates 都未实现。可以先在 ROG 独立实现及测试，不能标为正式 Product。 | foundation L1375–1410，git grep；ADR L3–9、L155–160；B216 L88–92；CODE+DESIGN |
| 7. P0 先修什么？ | **BLOCKED**：明确普通与 AP 所有签发锚；唯一 authority/HEAD/anchor 与预留；旧 DATA 部分回滚和执行锚；一一对应 DDL、分型目标、三库+Static gate、Raw/意图发布和 Current CAS。具体阻塞及顺序见 ROG_BLOCKERS。 | B215/B216、foundation、Static publication/abrupt recovery 的源码核证；CODE+DESIGN |
| 8. 哪些 UNKNOWN 可保留？ | **PARTIAL**。历史 Radio/BSSID、AP站点区段、历史真实 owner、车辆/peer 不明确、设备时区/换机证据、9001用途等可保留未知；不能强行注册或覆盖 Current。不是实施前置的数据补齐任务。 | D17/D18/D19 prior blobs，D20-PRE 语义限制；REAL_PRIOR |
| 9. Golden 能否支持第一轮 Product？ | **PARTIAL**。19 G0+21 G1 足以作为 first-pass parser、身份/关系反例及验收设计基础；主线仅7份已 pin fixtures（5 G0+2 G1）；没有新 Schema 的真实完整 AC 命令、AP radio/wlan 实测、原生进程恢复或 G2，不能单独判 Product 通过。 | 固定 manifests、87701676/3ace2693 tests、Golden matrix；VERIFIED_BYTES+TEST_ASSET+REAL_PRIOR |
| 10. 哪些需 Windows？ | **NOT VERIFIED**。原生目录/文件 identity、HEAD+anchor 持久更新、ACL/lock、PID+creation stamp退出/后代、转根 fencing、SQLite 跨文件恢复、强退/重启冷读/资源释放、真实 Product UI 和原 Raw。整套 CONTROL+anchor 原位同步回滚无外部信号不保证自动检测。 | B216 L7–12,L28–35,L53–92；现有 native publication/abrupt writer recovery；DESIGN+CODE，无 PRODUCT/WINDOWS 实跑 |

**关键裁决：B215/B216 在逻辑方向上接受 D20 的 A，且比 D20 更明确地分离身份登记、CONTROL 发号、AC 采集主体和 AP 观察对象。但在当前主线没有一个已运行的 resource_identities/fit_ap_devices 新模型。** 不能把名称相近的旧附表、已上主线的 ADR 或旧 native guard 当成新签发/反回滚的实现证明。

## 3. 真实数据支持边界

杭9 117 普通、683 FIT-AP（3 AC：0/189/494），杭10 76 普通、950 FIT-AP（3 AC：0/0/950）；已有关系是静态证据，不是实时 AC 采集证明。两线无已核证 AP 普通管理地址/source bindings，B215 禁止 AP address_id/role、只以 AC 核证观测冻结 captured_ip 的方向匹配现有数据；但具体直连许可和 observation freshness 仍待正式实现。不能把 AC 的 address_id 借给 AP。普通设备实际 PRIMARY/BACKUP 合同不变。

D18 244343 杭10 unresolved 空原因、1349 杭9 ambiguous、917630 matched 历史拓扑未核证：禁止从当前名称、唯一派生 alias、IP/MAC/SN 推断全局身份，禁止 peer/local 互换。缺 Radio/WLAN 实测、事件归属时点、AC transport 原字节，UNKNOWN 保留。D13 9693/9693 仅引用既有固定报告，未重跑；新回归 5G0/2G1 是已集成测试资产，未执行。Golden 19/21/0，无新样本，无 G2。

## 4. 源证据索引（sha256 精确 Git blob 字节）

以下 base 统一为 3ace2693f1a05231feac9c35976a32c3235f1d89，除非注明。独立 git show/grep、git diff 和 Python hashlib 凭同 SHA 可复现；正式库、原始数据均未读取或写入。各专项报告附详细行号。

| 文件 | SHA-256 |
|---|---|
| docs/architecture/netconsole-v2/ADR-FIT-AP-ENTITY-AND-EVIDENCE.md | 8d129cbd230ab5a30b7e512cd6cb11ce730dca5467f3ff50ac1095cb715f5834 |
| docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md | e7fffae938899024956f1033df1f0de7392a61dee50f84e71c8eb6ddcb6a843d |
| src/netconsole/repositories/v2_integer_foundation.py | f5546fcee4eca16b9e681bc57cf5549a556333995e15b67a4a1ba1d9e758aa39 |
| src/netconsole/repositories/v2_persistent_fit_ap_target.py | d04485900ba26ab5574a2f55f9bbffb5475a57b434286392aaf9cd54bcae139c |
| src/netconsole/core/v2_integer_identity.py | 22b62d2edc3ddcd0736ddd9e874603b60aac0bed094752e24073e0770c137122 |
| src/netconsole/backend/v2_product_runtime_ac_resources.py | 63620ac410f5e8826be0112969173e58fd0ff7890ff697c0ae18a3ba1419d93b |
| src/netconsole/backend/v2_product_static_publication.py | 002fa3f838363bd094fb8964b8482a53746bb721bfaef5636f4a71b7a69f9620 |
| src/netconsole/backend/v2_product_abrupt_writer_recovery.py | a18492ef46f4126427bb82a0812bf8f3ed76e28957fcdd6b9ceb062a6fcca346 |
| tests/test_d18_mesh_history_evidence.py | a754d9ff623b63d93b2b5bedd21b79b2bb6ddf76123198d742c1545301535588 |
| tests/test_d19_g0_parser_regression.py | 2ba673b88df6995bdcf13ce3b18765a6e2c38e551f9f1172b698ae65eb662c0e |
| tests/test_v2_product_close_failure.py | cb56655d6fdb7414fb5764673bf6ac500e4c31138db3fa992d538ccae9116f17 |


| 历史证据（独立 Git 提交） | SHA-256 |
|---|---|
| a0a3a741cea7faa374a11d1de2abb6847ddae7bc:dot/reports/d20-pre/D20-PRE-IDENTITY-ARCHITECTURE-DECISION.md | 9d3ec7862549edaebb04bea25be0bf359591b5f39fdfd7367c2fab4479189d30 |
| a0a3a741cea7faa374a11d1de2abb6847ddae7bc:dot/reports/d20-pre/SHA256SUMS.txt | dd358cd1aba1318f61acca0782fbfbc85c2e28a299c986503fa2502aa510a18d |
| d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json | 77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba |
| d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/datasets/fifth-phase/d18/D18-MR-MESH-EVIDENCE.json | 59f4e57fbc7323af29b5cdb9fc3bbe3d8a153e97e444f1029add8e9946d375a5 |
| d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json | 2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191 |
| db899df9e73c3f03cf1c2ca3b152f63d68fd175d:W326_FIT_AP_IMPLEMENTATION_REVIEW.md | e7ca3a7240165fda22049e4bba74b47ed027f7f70ff1929029bebe173d9035d9 |

## 5. 交付与下一阶段

- [身份签发](D21_IDENTITY_ISSUANCE_AUDIT.md)
- [真实数据适配](D21_FIT_AP_REAL_DATA_MAPPING.md)
- [四库身份引用](D21_FOUR_STORE_REFERENCE_MATRIX.md)
- [Raw-first/恢复](D21_RAW_FIRST_RECOVERY_AUDIT.md)
- [Golden 接入](D21_GOLDEN_PRODUCT_ACCEPTANCE_MATRIX.md)
- [ROG 实施阻塞](D21_ROG_BLOCKERS.md)
- [SHA256SUMS](SHA256SUMS.txt)

当前独立裁决已完成；**D21 Product / G2 = NOT VERIFIED，待 ROG**。独立证据分支从 D20-PRE 交付派生，只增报告。不修改 V1/V2 生产代码、正式 Schema、原始数据库或 CONTROL；不调度研发、不执行采集和故障注入、不重建数据根、不研究 DHCP、不重复原始数据扫描和 D13。

## 收口时远端增量复核：B217/B218（优先于正文此前宽范围候选）

推送前后独立远端回读发现 nc-v2 已由指定 `3ace2693f1a05231feac9c35976a32c3235f1d89` 推进至实际 `4bde678191d2451ed9ec055d6448d7e710719b84`。新增两提交：
- `0522779941a99032ec3f4b8218125269c7de8ed4` docs: narrow first FIT-AP issuance to same-root recovery。
- `4bde678191d2451ed9ec055d6448d7e710719b84` docs: separate head advancement from issuance recovery completion。

git diff --name-status/--stat 证实仅修改 `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md`（+62/-6）；实际 HEAD 下该 blob SHA-256 `5c4e823c2e010f01e808decee75da6c238b910234f874a6ff3324e150e969b5f`。**生产 code / fixture / data 证据均未变化**，无需重新执行 D13 或其他数据任务。固定源码行号以指定 SHA 为证，最新合同第7节（L95–147）优先于本报告此前 B216 宽范围设计描述。

| 最新设计变更 | D21 裁决与验收调整 |
|---|---|
| 首期仅同根单写，跨根 REBIND 不支持写入（L4,L65,L82,L95–105,L146） | 接受范围收敛。首期不要求完成合法转根写入，H09/H10/F05 证明任何转根、复制根、同路径替换先拒写，binding_revision、claim 与库不变；未来 REBIND 独立审批。 |
| 完整 U 持久核证（S1）成为区间不可撤回点；HEAD→anchor，S2 才允许原活写者用号（L43–49,L100–105） | 修正此前只写 S2 烧号的表述。完整 U 后必须向前烧入或拒写，未证之前不得外发/写实体；完整 RESERVE 缺 U、残缺/反向序列拒写。 |
| HEAD/anchor 对齐不等于业务恢复完成（L107–128） | RESERVE-U、RESULT-U、EPOCH-U 必须分别核证原 intent/终态/claim；同一 U 幂等推进，不得第二次预留或将旧 claim 重新激活。 |
| S2 完成却无 Static 见证、且核证精确前态时，恢复者只可 ABORTED_BURNED；禁止自动重做 S3（L120–125,L130–136） | 接受安全收敛。原稳定观察锚保留中止决定；同观察换摘要/投影/receipt 不能重发号；首期不提供另行重核证能力。确有 S3 后态只能补 S4/S5；存在未知/矛盾证据拒写。 |
| 明确双锁和 authority gate→site transaction gate→DB txn 顺序，覆盖 commit+读回（L97–105）；F01–F05（L138–146） | 设计上补齐锁序和头推进分流，测试仍 NOT RUN，实际 Windows 原生原语、死锁、旧 epoch、断电与强退证据缺失。 |

仍未解决的冻结/实现项：普通 DEVICE 非 AC Task 签发的 durable operation-specific stable anchor；同根 DATA 部分内容回滚/执行身份核证；Static witness 前/后摘要规范非循环定义；类型化四库消费者、Raw 未封存窗口与实机 Product 证据。整体 CONTROL+anchor 原位自洽回滚无可信外部触发的威胁范围不变。最新 B217/B218 仍为 **PROPOSED/NOT RUN**，不是实际签发实现。唯一推荐不变：CONTROL 单权威发号、resource_identities 单 Static ledger，普通与 FIT-AP 独立业务表，entity_registry 至多只读同号视图。
