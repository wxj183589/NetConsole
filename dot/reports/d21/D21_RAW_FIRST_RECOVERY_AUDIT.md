# D21-04｜Raw-first、四库部分成功与恢复安全独立审核

- 实际 GitHub nc-v2 与指定基线相同：`3ace2693f1a05231feac9c35976a32c3235f1d89`。
- 方法：固定 Git 对象的 `git log/show/grep`、行号调用链、按业务作用域比对已有测试**源码**，不执行测试、不读现场 Raw、不打开数据库、不修改 CONTROL/生产 Schema/代码、不故障注入。D13–D20-PRE 只引用已交付证据，不再执行。
- 等级：S＝源码静态证据；T＝固定测试资产（NOT RUN）；D＝已核证脱敏数据范围；P＝真实 Product 实际运行（本轮无）。下面 PASS 仅限指定机制源码核证，不表示 P 通过。总体 **PARTIAL / Product NOT VERIFIED**。

## 10项风险核证

| 核验对象 | 当前实际行为、证据 | 状态/下一步 |
|---|---|---|
| Raw 先于解析结果持久化 | `src/netconsole/application/rail_transit/v2_persistent_raw_pair.py:20–73`：仅批准的既存空槽、限长、两个原生文件身份必须不同；Raw 写入后重新打开并逐字节比对、保持读 pin，再写 receipt 然后核对 receipt。实际默认函数 `v2_integer_persistent_bootstrap.py:531–562` 调 Windows WriteFile 循环与 FlushFileBuffers。AC `v2_persistent_fit_ap_resources.py:405–416` 在 parser、post-capture stop gate 之前 persist；光衰 `v2_persistent_fit_ap_optical.py:140–162` 先发布 pair 再分析。 | **PASS（S，已封存数据的顺序），PARTIAL（未封存窗口）**。Raw-first 不等于每条网络响应均即时持久、文件对不等于原子事务；掉电/磁盘硬件完整性 NOT VERIFIED。 |
| Raw receipt 准确身份 | AC `v2_persistent_ac_resources.py:163–168,229–291,295–345` receipt 绑定 capture(scope含 site/source/gen/ac/address_id/role)、session、观测时间、原始长度/hash；发布前逐字节重建 receipt 并比核与 admission 完整元组及 pinned root/file identity。光衰 `v2_persistent_fit_ap_optical.py:116–145,189–209` capture 包含 AC/AP 及来源、目标端点，receipt schema 2 保留 assignment period（存在时）。 | **PASS（S，旧模型精确绑定），PARTIAL（新模型）**。AC collector 的 admission.device_id 不是 AP subject；需新契约冻结 cohort/行级 subject id/class、观察锚和 authority claim，不能由 Raw 文本 IP/名称猜实体。 |
| Facts 绑定原始证据 | AC commit `repositories/v2_persistent_fit_ap_resources.py:138–166` 调 exact Running admission 后写 Current、immutable Fact（evidence/raw projection）、terminal。光衰 `repositories/v2_persistent_fit_ap_optical.py:161–186` rows 验证 target/address/source/generation/receipt hash，Current 和 History 索引 terminal 同事务。光衰历史按 Raw 重解析可复核，不把未存在的独立 optical Facts 表写成已实现。 | **PASS（S，当前两路径终态写入），PARTIAL（新模型）**。新 AP identity/Static issuance 与共享 evidence binding 未落地；不可把仅 hash 或 fact_count 当独立授权。 |
| Current 从有效 Facts 恢复 | AC `application/rail_transit/v2_persistent_ac_resources.py:544–605` 读取时必须唯一匹配 terminal History、Tasks/admission、原生 Raw/receipt 身份及字节，再核验 Fact 和 Current 同投影；未知/RAW_ONLY 不抹掉原证据。光衰 `backend/v2_product_runtime_optical.py:614–640` OBSERVED 路径重解析 Raw、核对数量和 Current。已有返回包重复导入 Current 重建测试见下。 | **PARTIAL**：可核证投影≠所有本地重启可自动修复 Current。普通 AC 和光衰 cold recovery sealed pair 默认 RAW_ONLY 而不是补造 Facts/Current。返回包修复仅证明专用测试场景，不扩展本机恢复/P2。 |
| History 事件身份 | `repositories/v2_persistent_collection_tasks.py:488–564,1790–1813,1828–1870` 终态检查 Tasks/History 同原始 task/session/op/site/source/gen/target/address/role、receipt/file IDs/locator；冲突拒绝，原有 RAW_ONLY exact binding 才容许同索引提升；原始光衰、AC 错误状态读有业务验证。SYSLOG 专用 segment reader（1828–36），不能将一般 target 强行用于站点级 Syslog。 | **PASS（S，旧的选定历史读边界）/ PARTIAL（新域）**。新 typed id 应显式角色、采集者、被观测者、不覆盖历史归属；未知关联保留观察/候选。 |
| 重启重复消费 | `repositories/v2_persistent_collection_tasks.py:499–564` 检查历史与终态一致，已有 terminal Tasks 缺索引只允许同 receipt 恢复原时点；同任务历史冲突拒绝。AC 普通批次恢复 `repositories/v2_ac_resource_batch_origins.py:92–122` exact origin 且无现有 History/Fact 才 settle；光衰 `backend/v2_product_runtime_optical_recovery.py:24–107` exact predecessor/local source/original task+AC+endpoint/timestamp，sealed→RAW_ONLY，无重采。 | **PARTIAL**。旧链可拒重复和错范围，不等于新签发意图唯一。冻结 stable decision anchor 与 immutable input digest（非 receipt hash/parser version 变更就新领号），重复恢复同一 AP/ID/Fact 数；无实际 Windows 运行。 |
| 中断证据丢失窗口 | Raw pair `v2_persistent_raw_pair.py:48–73` 空槽防覆盖；异常时可能留下 payload 或半 receipt，不能算已封存。AC `v2_persistent_fit_ap_resources.py:328–405` 把完整已返回命令暂存在 outputs/payload；405–412 才在异常或正常结束持久化。因此硬退出在回调前，内存中已返回的命令可能未落盘；光衰也存在 collect→receipt→publish 前窗口（140–142）。 | **PARTIAL（S）**。已封存 evidence 保持不变；未封存窗口不虚报。ROG 需明确可持久确认的最小采集单元、未封存结果的失败诊断、是否要求命令级 checkpoint；无强杀实际证据。不要求恢复时重新 SSH 来伪造旧观察。 |
| Writer fencing | `backend/v2_product_abrupt_writer_recovery.py:15–82,84–117` native Windows PID/creation time、wait state、子进程枚举、退役 witness 与原 launch/site/control DATA identities exact（缺证拒绝）。`v2_product_launch_rotation.py:370–425` retired writer 先验证与 Static ancestor、挂起任务；`v2_product_runtime_admission.py:270–293` pin root/four stores/Raw/guard，pending publication 阻断，前后 receipt check。 | **PARTIAL**。现有 root guard/Task owner 是 B216 可复用起点；非 B216 的统一 authority/epoch gate。旧进程/旧 root 静态快照并行写的全入口 fence（分配、Static、发布、后三库）尚需实现。PID/句柄/后代退出实际证据待 ROG。 |
| 跨库部分成功 | `repositories/v2_persistent_collection_tasks.py:195–243` exact site/domain/version、禁止 live journals、Tasks on-disk main、ATTACH History + opt-in Dynamic、DELETE rollback journal、FULL sync（包含 Dynamic 时两 attached 均 FULL）、BEGIN IMMEDIATE、异常 ROLLBACK。AC/optical terminal 按上表三库写入；Static 与外部 Raw/CONTROL 不在这个事务。 | **PARTIAL**。不能把三库 ATTACH 声称为四库+CONTROL+Raw 原子事务，也不声称任何文件系统/硬件断电必然安全。Static 单独提交/未发布时必须由发布见证恢复，不能见 ID 就对外/更新 Current。 |
| CONTROL 回滚 | B216 `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md` §1–4（PROPOSED）明确独立 anchor+HEAD+journal、S1–S5/ABORT/REBIND；当前 `git grep -n -E 'resource_identities|entity_registry|reserved_through|head_sequence' <SHA> -- src/netconsole` 无目标身份签发实现。`v2_product_static_publication.py:60–73,89–105` CREATE_NEW/flush/readback/no-replace 与 pending guard 是可复用原语，并非全新签发头。 | **NOT VERIFIED / 新合同未实现，P0 先实施**。严禁从 DATA max_id、sqlite_sequence 或目录最大头恢复权威；同一 authority 多根仅绑定一根写。整个受信 CONTROL 与独立最新锚在同原生位置自洽回滚、无外部信号，本地不可区分，B216 §1明确范围外；外部报告/可信证据/撤销授权触发只读与重新独立授权。 |

## 冷恢复的真实边界：不把保留证据宣称自动补完业务

1. AC ordinary `backend/v2_product_runtime_ac_resource_recovery.py:97–158` pin 目录与 pair，非原 writer/generation、文件 alias、receipt 无 Raw、错误 receipt 均拒绝；未封包/损坏 JSON 保留原文件，不作为可信捕获。由 `repositories/v2_ac_resource_batch_origins.py:92–122` exact terminal RAW_ONLY 或失败/取消，无 Facts/Current 写。其余存在部分 History/Fact（`v2_product_runtime_ac_resource_recovery.py:203–234`）计 unconfirmed，保留待审；不能无凭证覆盖。
2. AC resident 的 recovery 仅接受 retired activation 的原 endpoint 和空/未 provisioning slots（37–95），非空证据不被此分支直接消费。安全拒绝与“全部场景自动恢复完成”是两件事；缺证时只能停留 unconfirmed，若要求实际 Product 自动补齐，ROG 应定义有 seal 的 resident path/穷尽验证，不把普通批次推导到 resident。
3. 光衰 `backend/v2_product_runtime_optical_recovery.py:50–107` 首先匹配原 admission 文件对, 未封 receipt 的 bytes 保留，刻意不当作可用观察。有 DRAIN_UNCONFIRMED 仅原四项 raw binding + History 完全一致才 confirm；存在意外 History/partial 转 unconfirmed。sealed 终态 RAW_ONLY，非封存 FAILED 或 CANCELLED，未生成 Current。历史时间不改写到新 writer。
4. 新 Static AP identity allocation、publication 与后3库投影不能用当前 terminal path 直接证明。必须 S0 Raw sealed → S1 reserve + witness(PENDING) → S2 committed HEAD/independent anchor → S3 同 Static transaction typed row/ownership/intent witness → S4 Static publication verified + update published position → S5 原 execution/observation terminal + FINALIZE。重复 S1–S5 应核原决定或烧号而不是重新采集/重新分配。静态提交与最终确认的每个窗口都需要持久见证；冲突必须拒写。

## ROG P0 放行条件

- 真正落实 B216 单一 authority、HEAD/anchor 向前恢复、烧号、高水位、稳定观察锚、Static exact witness、原生 root identity / REBIND / writer epoch，实体 registry 不能独立发号。协议不是实现。
- 学习现有 code 的 Task/History/Raw 确认机制，冻结新 collector(AC)、subject(FIT_AP/可 UNKNOWN)、typed resource域及当前归属 revision vs event-time relation，不靠 IP/MAC/名称猜全局身份。旧 optical endpoint 的必要字段与 D17 真实快照无管理地址的事实交 ROG 定义，不造地址。
- 在新模型所有写路径持绑定当前 authority claim、root、四库原生身份及 gate，确保 epoch/rebind 与 commit 互斥。独立根不能只靠相同 site_id 或拷贝签发记录获得可写权。不同 authority/lineage/site 的数字不能直接当同一身份。
- 对每个受理、Raw flush/receipt flush、RESERVE/HEAD/anchor、Static commit、marker publication、Tasks/History/Dynamic terminal、FINALIZE 边界做隔离 Windows 实验，真实正式入口、固定 SHA、关闭后新进程 cold reopen。确认原 Raw 与 receipt SHA、原 Task/Session/Generation/collector/subject 映射、当前发布状态、epoch、高水位、ID 不复用、无双写、无重复采集，检查进程/线程/SSH/Socket/锁释放。新样本和新 G2 只由 ROG 产品核证。
- 未封存响应丢失窗口：先冻结 durability SLA/最小确认单元。本机进程中断不应把未 seal 数据标为 OBSERVED 或制造解析结果；已有完整封存原证据不能被后续重试覆盖。P0 是“有效证据及公布身份/结果不丢、不重”，逐命令 checkpoint 是否必要由真实业务决定，不擅自新增无关复杂设施。
- Product 失败关闭不等于完整业务恢复：针对上面 resident sealed/partial、RAW_ONLY、已有冲突 History、Raw 成功 Static 失败以及 Current 需要重建，证明可读回/继续原投影或明确可诊断的保留终态；停止未完成不能伪造完成，已有不可破坏不了。

## 现有测试资产审查（T，均 NOT RUN）

| 源码路径/行 | 可核对的现有断言（边界） |
|---|---|
| tests/test_v2_persistent_raw_pair.py:73–115 | 模拟 pair driver 检查 flush/read Raw 顺序先于 receipt；身份/occupied/读回/receipt flush 异常不覆盖。非 Windows 真实硬件掉电证明。 |
| tests/test_v2_product_runtime_ac_resources.py:490,1076,1268,1721,2095,2317,2398,2424,2520–2556,2763 | exact Raw、Current、stop/恢复、冲突保留、owner guard、cold read 资产；普通批次预期 partial→FAILED、sealed→RAW_ONLY、冲突不成功，部分用例 mock SSH/写入如 2545–50。不能宣称实地运行。 |
| tests/test_v2_product_runtime_optical.py:311,525,869,1773,2303,2501,2559 | scope、晚到 collect 和恢复串行、错误解析保留、History cold read、commit failure 保留旧 Current；仍用旧身份约束。 |
| tests/test_v2_product_trackside_optical_recovery.py:48,151,235 | 只处理精确退役 Task、损坏不阻塞其他独立 Task、generic AC defer trackside；未绑定新实体签发。 |
| tests/test_v2_machine_transfer_ac_resource_current_recovery.py:79–150 与 tests/test_v2_machine_transfer_optical_current_recovery.py:92–155起 | 相同包重导补 Current / 同时点冲突，隔离模拟旧 schema；不是本机 Product 启动自动重建/新模型跨根签发权。 |
| tests/test_v2_product_close_failure.py:46 | shutdown Syslog archive failure propagation 合成测试，非现场长稳。 |
| B216 contract §5 H01–H13 | 设计候选负例/故障窗口，无实际新合同实现或本轮运行；整体自洽回滚 H13 分开“无信号范围外”和“外部触发后拒写”而非宣称本地全能反回滚。 |

## 最终证据等级与结论

**D21-04 PARTIAL；B216 新 CONTROL 发行/恢复门禁 BLOCKED（实现与原生验收未取得）；既有 Raw-first 已封存写入顺序/读回源证据 PASS(S)，真实 Product NOT VERIFIED。** 当前 G0/G1/历史证据不能支撑 G2；D18 的历史 peer/role/unknown 继续保留。未读取任何生产或原始数据，不以历史测试曾通过推导此 SHA 最新运行成功。D21 Product 等 ROG。

## 固定 Git blob 来源 SHA-256 （原字节，可复现）

以下每项取 `git show 3ace2693f1a05231feac9c35976a32c3235f1d89:<path>` 原字节计算 SHA-256，避免 PowerShell 输出转码；行号按对应 blob。证据等级 S（src/design）、T（tests）。

| path | SHA-256 |
|---|---|
| `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md` | `e7fffae938899024956f1033df1f0de7392a61dee50f84e71c8eb6ddcb6a843d` |
| `src/netconsole/application/rail_transit/v2_persistent_raw_pair.py` | `d2311a17c2b588ef633f7c2a78f651249d366464cf2806d43bf2b5ad36bb17d8` |
| `src/netconsole/application/rail_transit/v2_integer_persistent_bootstrap.py` | `eefba3bb0f3018fa72ef23d1ce0538aa4a0bd1cc9cad3c08a1fbd7d9ef8b7422` |
| `src/netconsole/application/rail_transit/v2_persistent_ac_resources.py` | `75a3c2761ac6397b4e4cc8df6632764742499735be7d55ef3b86b54f49173178` |
| `src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py` | `f1d821608a266a226c00ebf887bca62d6aa06cea1348ab6035d255556b6f7534` |
| `src/netconsole/application/rail_transit/v2_persistent_fit_ap_optical.py` | `a5005a37bd995c418ce20b86d5f7e4054f8d0eee68b9859f6c435d8d8268899f` |
| `src/netconsole/repositories/v2_persistent_collection_tasks.py` | `255939796ce88345bee91eb4cac113fc4033af32747e76f75eeb5617ae802eb4` |
| `src/netconsole/repositories/v2_persistent_fit_ap_resources.py` | `d3d163bd521305be24ddea807384ca964b9e706b842bee18cc219d163d768ad4` |
| `src/netconsole/repositories/v2_persistent_fit_ap_optical.py` | `1e10cea83189aa8dcf377bdfceee9f0377090a18fdf09411111ed9f4cdc950a7` |
| `src/netconsole/backend/v2_product_abrupt_writer_recovery.py` | `a18492ef46f4126427bb82a0812bf8f3ed76e28957fcdd6b9ceb062a6fcca346` |
| `src/netconsole/backend/v2_product_runtime_admission.py` | `05e869a7a1e4538c3535692c1fa1103fe4daad9a9057ca958e24b02227b08959` |
| `src/netconsole/backend/v2_product_launch_rotation.py` | `fa91bdb9291231005e7a33109ca746dd9f8e8ceec330b098b5dfab8771ed30db` |
| `src/netconsole/backend/v2_product_static_publication.py` | `002fa3f838363bd094fb8964b8482a53746bb721bfaef5636f4a71b7a69f9620` |
| `src/netconsole/backend/v2_product_runtime_ac_resource_recovery.py` | `a45d3c3949ea2012b7a725cb198898f12f00c659508df90e0a61ce6b238ab266` |
| `src/netconsole/repositories/v2_ac_resource_batch_origins.py` | `1ae4def93ea40bbcd5a5e0ed566ce676b7bbfe76adf926c3b5685c6633089901` |
| `src/netconsole/backend/v2_product_runtime_optical_recovery.py` | `cd941fdd91c73c90c86e2e24bd5f85530d02d1f06476f388215e40d687731cf6` |
| `src/netconsole/backend/v2_product_runtime_optical.py` | `9c7a38fac5eaa0f8f76536371f39a1a0d74b3abce0d3f35f2486a3c144230a09` |
| `tests/test_v2_persistent_raw_pair.py` | `d756c5ff30993cf578da35758adfebdf514e31e8cf667612ffec4f5e031997b6` |
| `tests/test_v2_product_runtime_ac_resources.py` | `a0172141375b6996d54d406577a5302267ca66b5f343c79190f763c4eae702ed` |
| `tests/test_v2_product_runtime_optical.py` | `d7aa44b304c12b238bbb496317421e1d965a3591a0196c7d2ccb346a3c62fb02` |
| `tests/test_v2_machine_transfer_ac_resource_current_recovery.py` | `b847bcf5d90a7c6230ca13b525e9a866d3b13a8953a6691a37cbb628a4027464` |
| `tests/test_v2_machine_transfer_optical_current_recovery.py` | `b30c5d3380380e1b2c137c96ffef8a14231566c243804fa9cab7baaa9e45f2a0` |
| `tests/test_v2_product_trackside_optical_recovery.py` | `3641c986c32485fb48e4befce1eb02beceb0ce9889bfbef519d6b8812eb95252` |
| `tests/test_v2_product_close_failure.py` | `cb56655d6fdb7414fb5764673bf6ac500e4c31138db3fa992d538ccae9116f17` |

## 最新远端增量提示（收口时复核）

实际 nc-v2 更新至 `4bde678191d2451ed9ec055d6448d7e710719b84`；相比本报告固定源码 `3ace2693f1a05231feac9c35976a32c3235f1d89` 仅 B216 合同新增首期同根设计（+62/-6，最新 blob SHA-256 `5c4e823c2e010f01e808decee75da6c238b910234f874a6ff3324e150e969b5f`）。生产源码与测试资产不变。本报告中此前的跨根 REBIND 合法写入和 S2 后可重试 S3 为旧宽范围候选，首期以后者第7节为准：**跨根拒写，S1 完整 U 即不可撤回，S2 头锚一致才允许原活 writer 用号；恢复时未有 Static 提交且精确前态只 ABORTED_BURNED，不自动重做 S3；RESERVE/RESULT/EPOCH U 必须在头推进后分别核证业务状态。** 具体增量及首期 F01–F05 详见 [总裁决](D21_EXECUTIVE_SUMMARY.md) 与 [ROG 阻塞](D21_ROG_BLOCKERS.md)。仍为设计候选、无运行证据。
