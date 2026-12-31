# D22｜真实数据资产清单与普通设备/FIT-AP 验收边界

**状态：PASS（既有脱敏资产的类别与范围核对）；PARTIAL（真实业务对应关系与归档覆盖）；NOT VERIFIED（新独立 ID Schema/Product）。**

本轮按用户最新裁决独立验收普通设备与 FIT-AP：两类业务表各自本地整数编号，跨域引用必须携带实体类型并受局点/目标作用域约束，不再以全局统一签发/复杂 CONTROL 作为前置；不改旧四库、不迁移旧数据、不研究 AP DHCP 或地址周期。正式主线固定 `4bde678191d2451ed9ec055d6448d7e710719b84`（主控远端核证）；相对 D21 基线 `3ace2693f1a05231feac9c35976a32c3235f1d89` 的变化仅 FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md 设计文档，不能把旧设计当作最新用户裁决，亦不能把新裁决称为已实现。

既有真实证据固定 `d86cf8040734bf9f3c228eec638491f8c60eccb3`。以下数量直接引用 D17/D18/D19 已核证脱敏 JSON/Markdown（证据索引 E1–E8），不重新访问原始数据、不重复统计、不自行创建测试夹具。D21/D20-PRE 关于全局登记方案的架构推荐已被新裁决替代，既有数据事实仍可复用。

## 1. 既有 D17 静态资产分类

| 旧静态表实际分类 | 杭9（site 1） | 杭10（site 2） | 解释 |
|---|---:|---:|---|
| devices 旧混表总行 | 800 | 1,026 | 原快照结构，非新表 |
| 普通实体 | 117 | 76 | 普通表应有的既有结构样本范围 |
| AC（普通内含） | 3 | 3 | 不额外计为 AP |
| switch（普通内含） | 32 | 31 | 保留源 kind，未经现场核验不改类 |
| MR（普通内含） | 旧 evidence 未列此 kind | 42 | 杭9 的 other 不擅自推断为 MR |
| other（普通内含） | 82 | 旧 evidence 未列此 kind | 不擅自细分设备类别 |
| FIT-AP | 683 | 950 | 新 AP 独立业务表的关系验收范围 |
| fit_ap_ac 旧关系行 | 683 | 950 | 数据已证存在一对多归属 |
| 每 AC 子 AP 数量分布（含 0） | 0 / 189 / 494 | 0 / 0 / 950 | 不公开实际 AC 身份；不推断当前在线 |
| management_addresses（旧全表） | 200 | 76 | AP 专属 management_address 行两线均为 0 |
| ports（旧全表） | 1,076 | 3,264 | AP 专属 port 行两线均为 0 |
| organizations（全表） | 38 | 37 | AP 有组织/区段映射均为 0；普通设备归属不是 AP 归属证据 |
| sources/source_generations/source_device_bindings | 0 / 0 / 0 | 0 / 0 / 0 | 资产快照尚未形成执行上下文，不构造授权来源 |
| Raw / 运行性 | 不由 D17 验证 | 不由 D17 验证 | 不能以静态数据直接发起现场任务 |

依据 E1 的逐站 `sites.1/2.stores.static` 字段 `devices_by_kind`、`fit_ap_checks`、`ac_child_count_distribution_including_zero`、`row_counts` 及 E2 结构报告。E1 在原 D17 核证时确认 12 个既有隔离数据库（3 局点×4 库）只读、quick_check 通过、各文件内 foreign_key_check 0、前后 SHA256 一致；本轮**只读取已发布 Git blob**，不声称重新验证数据库。两线 Dynamic 非元数据业务记录为 0，Tasks/History 业务索引为 0。不存在量化新 schema 真实签发、ID 分配唯一、采集、四库恢复、Raw/History 冷读或现场验收的证据。静态 FK 成立并不保证 AC 业务约束或实际拓扑完整。

### 冲突、重复与缺失须分级

- **可核证范围没有重复名称组**：E1 两线 `same_ac_name_groups=0`、`same_name_cross_ac_groups=0`，含 D17 对同 AC 名称 trim/lower 的核查。此结果仅对该静态快照的名称分组成立，不证明名称是主键，不证明重复 MAC、串号或物理安装一定不存在；不依据名称去重。
- **可核证范围没有孤立关系或非法在役关联**：两线 `ap_missing_owner=0`、`wrong_relation_kind=0`、`active_under_retired=0`；不能外推为当前 AC 健康、完整库存、历史归属不变。
- **历史候选冲突已确认，非物理重复设备结论**：D18 的杭9 ambiguous / duplicate_exact_alias 1,349 条存在派生别名多义、物理 MAC 和 SN 冲突。明确存在“候选关联冲突”，不能断言现场物理双设备重复或自动删除某实体。杭10 unresolved 空原因 244,343 条存在唯一派生候选但无实际 Radio；杭9 unresolved 3,015 条无候选，不意味着物理设备不存在。历史 matched 917,630 条当前派生候选一致而真实历史 Radio/拓扑未证。保持 UNKNOWN/AMBIGUOUS。
- **无数据不是零故障**：AP 管理地址、来源绑定、AP 组织/区段与端口行缺失为已证旧快照事实，现场可用 IP、光衰、Radio/WLAN、AP 拓扑皆需新的实际证据。没有新上传样本，不能利用地址、名称、MAC 或序列号替代 ID。

## 2. 单独站点 9001：有数据但真实业务用途未知

E1/E2 中 9001 旧 Static 仅有 1 FIT-AP，无普通设备、无 AC 及 fit_ap_ac 关系、无 site_profile；旧 management_address 和 source binding 均有 1 行。Tasks、Sessions、admissions、History 各 2 行；一个 FIT_AP_OPTICAL OBSERVED 事件的业务 AP 无 AC 归属，故为已核证孤儿业务关系。另一个 SYSLOG RAW_ONLY 全站事件五个 NULL scope 字段合法，**不再重复 D17 已纠正的三个假阳性**。此孤儿不是物理 DB FK 损坏，因缺业务关系行时原外键不报错。

状态：UNKNOWN 来源/用途，AP 缺归属为既有事实 PASS，9001 真实 Product NOT VERIFIED。**不纳入杭9/杭10 统计或 G2，不强制产生 AP/AC、绑定或归属、不删除旧数据、不迁入新库。** 在证据阅读视图明确标注站点未知、未决 AP；原始记录只按保留证据理解，新 AP 业务操作拒绝未确认对象。

## 3. 归档覆盖与真实性：数据证据不是 Product

| 已完成证据（限原范围） | 现有核证内容 | D22 不能宣称 |
|---|---|---|
| D18 24 个离线解析库/在线库 | 1,166,337 离线行、141,743 在线行，原 D18 行关系/关联覆盖，报告对全部离线 source/sample/session 缺失或不一致计数为 0。7 个含非空 WAL 的旧离线库先独立复制；当时原 DB/WAL/SHM 文件前后 hash 核验。 | 全现场档案完整、所有 Raw 字节均已读、所有设备当前在役、现场时间连续性或 Product 持久。 |
| D18 代表样本10个 | 5份离线有真实原始字节 offset/line/SHA，1份仅定位而未找到对应 Raw；4份在线只具 DB 行 hash 与 session 引用、无 Raw locator。 | 无原始字节样本不能升级为完整 Raw 锚点；存储行 SHA/规范 JSON 摘要不是报文字节 SHA；不能重建缺失 Raw。 |
| D19 Golden 40项 | G0=19、G1=21、G2=0；此前已复核已保留与新增样本字节；代表 AC 两组关系验证各自 AC–AP-A/B。 | G0/G1 不证明新 Schema 运行；没有 G2，不伪造 RFC5424、真实 AC 命令、Radio/WLAN/光衰样本。 |
| 归档完整性 | E3/E4 D18 scope、source_checks 和 row relations 是已有范围的结构/证据核证。 | 全量现场压缩包完整性、任何未分析的档案目录/文件、完整新库 Product 与 Windows 证据 NOT VERIFIED，不重扫、不补造。 |

## 4. 后续验收范围

ROG 在新的隔离测试环境中按最新实体分表决策，用以上核证关系验证普通 AC、switch、MR、other 与独立 AP 的读写边界。允许不同 kind 域数字相同，前提是每个跨域 API/Task/Raw/History/Current 引用携带明确目标类型和站点/作用域；绝不能从裸数字或查表命中猜类别，原 D17/D18/D19 数据不提供新的数值主键 Expected。保留原 Raw 及历史关系，不以旧数据库迁移作为验收步骤。

建议验收证据最小集合：新 schema 明确分表及独立序列；业务端 API 型别与作用域；AC collector 与 AP subject 分离；以精确观察证据获取实时 IP（无有效观察则不得直连）；当事件关联不足时保持 NULL/UNKNOWN，不创建虚假正式实体；独立 AP 的 Radio/WLAN/光衰历史必须能沿原任务或有效观察回链。实际 Product 跨四库原生证据仍 WAIT_ROG，不授予 G2。

## 5. 来源索引

E1–E8 全部是既有 D17/D18/D19 脱敏 Git blob；源码索引 S1 是固定主线设计基准而非已实施状态。每份 SHA256 系本轮读取 Git 原字节计算，未重跑旧资产核证。

| ID | Commit | Path | Git blob SHA-1 | SHA-256 | Bytes |
|---|---|---|---|---|---:|
| E1 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json` | `0df851f6c694bd41d54fc6ba175521b6ff0becc3` | `77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba` | 40869 |
| E2 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/fifth-phase/d17/D17-DATA-OWNERSHIP-VERIFICATION.md` | `f5ed0cc672fabf8815a7a5ed22c6235400c46534` | `71759a7ef6de47fd7d74d015ac22d514b49cedddc6af22d7bdaf88488ce3ee0b` | 5713 |
| E3 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/DOT-D18-MR-MESH-DATA-QUALITY-AUDIT.md` | `b0d2d324a8fdfcd0dab4e1823702a43a5c62ce21` | `16d07c52447af619d5da2faafa21c50227e116192e401e3125f0983d9e70b14a` | 10486 |
| E4 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d18/D18-MR-MESH-EVIDENCE.json` | `ee5d9c90febadee486830128d8eb28f0924adce4` | `59f4e57fbc7323af29b5cdb9fc3bbe3d8a153e97e444f1029add8e9946d375a5` | 22401 |
| E5 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d18/D18-RELATION-SAMPLES.json` | `8d4074aef66ba33c8a2c9191f6c5928ba79eb5f2` | `5c977495c625d16e2129a591b8bf9610378e3e81b2ea6e2bfcf66e247cb4c8dd` | 26194 |
| E6 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/samples/G1-D19-AC-09-TWO-FITAP.json` | `6c1fe2c85438f177fcd1b666080722f591c76828` | `6f2a280e6b0423215c3329e5d0f4136c58408bfb13d9b512d19545c648cb4036` | 650 |
| E7 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/samples/G1-D19-AC-10-TWO-FITAP.json` | `4196fc6c971c81502df846028e924c74b1f95f80` | `313eddf724934c9b02882d5df0e3c1de4d2d61cee112673b145fd7bf6f9c5d7c` | 650 |
| E8 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json` | `3c88a8620d9d8448c52438f6418546230f6cc8f9` | `2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191` | 90382 |
| S1 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md` | `02d887839efb480df2746c466de0b91015368053` | `5c4e823c2e010f01e808decee75da6c238b910234f874a6ff3324e150e969b5f` | 21745 |
| P1 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/repositories/v2_integer_foundation.py` | `b5366feed553fd2446ab5f9f5179651855c2b033` | `f5546fcee4eca16b9e681bc57cf5549a556333995e15b67a4a1ba1d9e758aa39` | 188636 |
| P2 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/repositories/v2_persistent_fit_ap_target.py` | `fbfc578142f7868e77bc5d0055e4e116e84b3755` | `d04485900ba26ab5574a2f55f9bbffb5475a57b434286392aaf9cd54bcae139c` | 3367 |
| P3 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/application/rail_transit/v2_persistent_fit_ap_optical.py` | `dbfa270777541c3ab7b8ff88a59df3a157ca8179` | `a5005a37bd995c418ce20b86d5f7e4054f8d0eee68b9859f6c435d8d8268899f` | 25636 |
| P4 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py` | `4b0a993365e76ff349ba6e38934d919613ba873a` | `f1d821608a266a226c00ebf887bca62d6aa06cea1348ab6035d255556b6f7534` | 19989 |
