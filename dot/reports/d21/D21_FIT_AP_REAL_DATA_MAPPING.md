# D21-02｜FIT-AP 真实数据适配独立核证

**结论：实际新 Schema 适配 PARTIAL；由现有数据支持的实体/归属语义 PASS；新模型 Product 验收 BLOCKED（设计尚未冻结、生产消费者未切换），Windows/现场 NOT VERIFIED。**

正式源码固定 `3ace2693f1a05231feac9c35976a32c3235f1d89`；由主控先行 GitHub 远端核验。D17–D19 既有证据 `d86cf8040734bf9f3c228eec638491f8c60eccb3` 与 D20-PRE `a0a3a741cea7faa374a11d1de2abb6847ddae7bc` 均以 Git blob 读取。审计方法仅 git show、grep、diff 与字节 SHA；不查询原始现场数据库，不重新扫资产，不运行 Parser/Product，不修改 Schema/生产代码，不涉及 DHCP 改址及地址周期。以下 PASS 只针对证据明确支持的语义，不表示新实现运行通过。

## 一、B215/B216 对照实际生产调用链

| 范围 | 固定源码及设计证据 | 新模型裁决及状态 |
|---|---|---|
| 独立业务实体 | B215 ADR（下文 A1）22–30 已明确 `resource_identities(resource_id,resource_class)` 仅登记类别，`devices` 只含普通实体、`fit_ap_devices` 专属 AP；AC仍是普通设备。B216（A2）7–13、37–52 将签发唯一权威置于 CONTROL。实际 P1 1375–1398 的 `devices.kind` 仍含 `fit_ap`，`fit_ap_ac` 两端外键均指 devices；P2 156–195 注册仍通过 `_insert_device_with_addresses(..., "fit_ap", ...)` 写入旧表。 | 架构方向与 D20-PRE 一致（PASS，设计）；`git grep` 在 src/apps 未找到 `resource_identities`、`entity_registry`、`fit_ap_devices` 或 FIT_AP_OBSERVED_TARGET 实装符号。物理分表/新签发/业务消费者尚未切换，NOT VERIFIED。不能用另一个 `entity_registry` 再分配 ID；若保留名称只是同一权威的读接口/同一登记，不得在两个表并行签发。 |
| AC 采集主体 | A1 54–77 将 DEVICE_ENDPOINT 与 FIT_AP_OBSERVED_TARGET 区分；AC 清单为单项 DEVICE_ENDPOINT Task，不为每个 AP 伪造任务。P3 64–93 的 AC target 必须为有效 DEVICE(kind=ac) 且同一当前 source binding；P4 229–290 的 AC 收集在 pinned root 及批准 endpoint 下发布 Raw receipt，再返回投影。 | 既有清单与每项 AP 子资源关系支持此主体/对象区分（PASS 语义）。清单任务应继续只表示 AC；把任何观察 AP 行作为该 AC Task 的执行设备会破坏真实关系（拒绝）。新 typed target 实装仍待 ROG。 |
| AP 确认及归属 | A1 46–52：名称/APID/IP/单个来源 local ID 皆非主身份，SN/MAC 必须作为证据核对，冲突允许 UNRESOLVED/AMBIGUOUS；初次 confirmed 登记同事务建立首条已证 AC 归属、缺行不自动退役。P5 82–99、102–176 目前依赖唯一名称+序列号/APID、地址回显 MAC/IP 同行，与当前位置和原 Raw 证据核对；P2 182–195 才写 AP/AC 关系。 | 当前既有脱敏 AP 结构只支持同一次资源快照的归属验证；不能把现有 V1/V2 数据行号、UUID、名称、IP、MAC 或序列号直接转换成新正式资源 ID。新模型应核证物理证据后才通过唯一签发权威登记，并保持原属证据，不依据历史对照样本自动签发。PASS（语义）；Product NOT VERIFIED。 |
| Radio/WLAN | P6 240–304 主要通过清单与解析资源 JSON 行，BBSSID 通过名称/APID 候选且冲突标记 identity_unproven；可选 BBSSID 投影超限会保留 Raw 而省略。A1 79–87 提出命令、kind/ordinal、原定位和跨命令证据约束。 | Radio/WLAN 是 AP 下明确类型/父作用域的子资源，不占普通设备实体 ID；如有资源独立 ID，必须以注册实体和精确子关系定位，不能凭 radio_index/SSID 推断历史或跨 AP 同资源。目前没有稳定 Radio/WLAN 子资源编号及实际 BSSID 的历史测量真值；新 Schema 的子资源 FK/复合键/退役规则需由 ROG 明确冻结，不能拿 JSON 存在当作 relational 实装。PARTIAL/UNKNOWN。 |
| 光衰主体与证据 | A1 60–75 要求 FIT_AP_OBSERVED_TARGET 必带 fit_ap_id、ac_id、assignment_generation、原 observation_key；直接连接只采用原核证 captured_ip，不存在 AP address_id。执行来源与观察来源分开。P7 325–375 的 native optical 历史回读仍使用 IntegerFitApRequest、item.device_id/address_id/role、两个旧 source_device_bindings。P8 12–63 直接目标核对仍要求 AC/AP 同一 source generation 和 AP 管理地址；P1 1139–1154 Dynamic 的 FIT_AP optical Current 仍依赖 address_id。 | D17 两线 AP 专属管理地址及来源绑定均 0，故强制旧 AP address_id 或两端 source binding 并非真实资产可支持的实体必填项。新模型不能借 AC 的普通管理地址来满足 AP 目标；没有经过本次核证 observation 提供的可用直接连接端点，则拒绝直接光衰任务，不能自动拨错目标。AC 中介观测应明确 AC collector + AP subject，不要求虚假的 AP endpoint。采集方式与来源权限需逐 operation 冻结（P0）。PARTIAL/NOT VERIFIED。 |
| 普通设备管理边界 | A1 28–30 规定普通列表及创建、导入、凭据、终端、通用采集不得接受 AP；P9 224 仍有 Renderer 过滤 fit_ap。P10 221–225、283 的旧目录 kind 集合仍含 fit_ap（读筛选/API 未物理隔离）；P5 102–176 为 AC 资源登记专属生产入口。 | G1 AC/AP 结构样本支持 AP 不出现在 ordinary device 管理列表这一业务 Expected，而非当前旧 DB 物理 membership。普通 AC 的创建编辑不影响其独立 AP 行；专属 AC 无线入口才读写 AP、Radio、WLAN。前端过滤只能是旧模型可见性防线，不能视为新 Schema 隔离完成。PARTIAL。 |
| 原任务与历史身份 | A1 63–77 强调任务、Session、source/generation、原观察来源两栏，回读按原目标，当前改派或退役仅阻止 Current 晋升。P7 368–374 已核对原来源绑定、并明确不依赖今日 AC 父关系。A1 121–127 提出 Current 提交复核的共同 gate。 | 源证据建议保留历史身份和归属版本，但原合同仍以旧混表和地址引用实现；新型回读和 Current 仲裁尚未落地。D18 的历史 peer/local 语义提供反例，不能把最新实体/拓扑覆盖历史；不要求所有历史观察已有 AP confirmed ID。PARTIAL。 |

当前基线相对 D20-PRE `cc3063967381ad9603ef76c0c6391deb5fa0f115` 的生产源码差异只有 P11 416–431 的普通 AC Owner DRAIN_UNCONFIRMED 原关闭/索引证据重试（非重新采集）修复。合入 ADR 与恢复合同、测试夹具不代表签发或新 schema 已完成。

## 二、已核证资产如何转为新模型验收依据

引用 E1 既有 D17（12 个隔离库事先 quick_check、外键、前后哈希均通过），本轮不再运行。在原已核证 Hang9/Hang10 关系样本中，普通设备含 AC 数量分别 117、76，AP 数量分别 683、950；AC 分布分别 3 个（0/189/494）及 3 个（0/0/950）。D17 无错实体类型、在役 AP 挂退役 AC 数为 0，但此为先前静态输入，非现场运行状态。

| 目标 | 现有 Expected（不外推） | 不能据此证明的字段/状态 | 等级 |
|---|---|---|---|
| AC 与 AP 数量边界 | 杭9 117 ordinary（内含 3 AC）、683 FIT_AP、683 归属；杭10 76 ordinary（内含 3 AC）、950 FIT_AP、950 归属。普通清单不应显示 AP；独立 JSON 验收仅对这一核证快照的关系。 | 新 Schema 真实导入的完整数量、ID 不重复、签发高水位、ACL/epoch，及下一次现场实际库存是否相同。 | 已有 DB 结构证据 PASS；新 ID/Product NOT VERIFIED |
| AC 子资源关系 | E2/E3 各一组真实脱敏 AC 对两 AP（FIT-AP-A/B、各自不同串号/MAC alias、same parent；真实来源摘要保留）；断言两 AP 不合并、不会污染普通设备 API。 | alias 不是实际完整 MAC/SN，跨时间/局点真实设备稳定 ID、AC 改派或换机、完整命令 parser 都未核证。不能拿此 JSON 直接作为 live registration payload。 | G1 PASS/真实 Product NOT VERIFIED |
| 零 AP AC | 两线各有核证静态零子 AP 分布；支持数据模型允许 AC 无子实体。 | 不能推断现场盘点成功返回空；无法证明完整命令回执、空库存导致 Current 保留或改变。需有效空库存及失败/截断两类原命令证据。 | G1/结构 PARTIAL |
| 组织/区段与 AP endpoint | 两线 AP 组织/区段记录、来源绑定、管理地址、端口行均 0（原快照范围）；可空/未核证，不虚构。 | 不能据此断定真实现场 AP 没 IP，或每次 dis wlan ap all 的回显均包含可连接 IP；是否适合直接光衰必须按当次 observation 确认。 | 已有 DB 证据 PASS；直接光衰 NOT VERIFIED |
| 9001 | 单 AP 无 AC、来源未知、无 site_profile，旧 Tasks/History 2/2 对账；其中 SYSLOG RAW_ONLY 空目标五字段合法（E1）。 | 不能将其当作正常活跃 AP 模型。保留历史而非凭空补 AC、删 AP、创建假 ID；归属 UNKNOWN，不导入已确认新实体。 | 已有 DB 证据 PARTIAL |
| Radio/WLAN 子实体 | E4 D18 关联材料及 E5 manifest 支持保持 Raw 输出和 peer/local 分离的验证约束。 | 真实 Radio 编号、WLAN/BSSID 实测、事件时点物理 AP、真实 topology/站点关系缺失；不将名称/SSID 或 derived alias 当作稳定标识。 | PARTIAL/UNKNOWN |
| MR/MESH 历史观察 | E4 已核证 244,343 条杭10 unresolved、1,349 条杭9 ambiguous、917,630 条 matched 不证明历史拓扑；连续性核证仅表示原关联/存储一致，并非现役 AP 身份正确。 | 不能按今日 AC、IP、候选唯一派生 MAC、local radio 或当前名称生成历史 confirmed FIT_AP ID。事件时点真实身份、Radio/站点拓扑仍 UNKNOWN，不能覆盖 Current。 | G1/真实历史结构 PARTIAL |
| 合法原始事实与历史 | E5 G0 19/G1 21/G2 0；E6 D20-PRE 矩阵 40 项仅 pin blob/Expected；当前主线 P12 1–75 已引入两份 D18 G1 反例，源码测试说明其 native fixture 含合成 MAC，不是 G2。 | 无新 FIT_AP 正式 schema 的真实 Product：原始 AC 命令/光衰命令返回、原观察绑定、Raw/History/Current 冷读、Stop/Recovery、Windows 长稳都需要真实证据。 | PASS 资产与语义；D21 Product NOT VERIFIED |

现有 40 份资产仅用于 Parser、关系和历史语义断言；无新数据集生成。与本次 FIT-AP 强相关的两份 AC G1 不是原始 AC 命令报文，无法用于证明 dis wlan ap all 真机解码；不制造 RFC5424、真实 Radio 或光衰原始证据。旧模型 AP 地址专项不在本轮范围。

## 三、给 ROG 的最小 Product 接入证据与 P0

1. **P0：冻结签发与物理表。** A1/A2 设计与 D20-PRE 相容：CONTROL 唯一签发，Static 的 resource_identities 作不可变类型登记/发布见证引用，不再独立发号；普通 devices 与 fit_ap_devices 不各自自增。如果保留 entity_registry 名，只允许同一权威的一套逻辑登记、只读投影，不能双签发。新 DDL 需以同一写事务验证登记和实体恰一对应、AC 必须 DEVICE/ac；缺归属的未决 observation 不签 confirmed ID。新版本和恢复机制待冻结。
2. **P0：确认每次采集入口。** AC inventory 的 collector、target 与 AP subject 分离；拟议 AP 直接光衰必须从已核证原 AC observation 取 `captured_ip`、关联版本与两组 source/generation；禁止借 AC address_id、旧 AP address_id 或伪造 source binding。原 observation 对应原 task/session/receipt/line，不与新执行来源混淆。未核证或过期应拒绝直接连接/复采；禁止对现场旧快照执行真实任务。
3. **P0：证据视图与历史。** Raw 保留解码表示层/命令状态、顺序、定位、sha；正确性建立在完整命令回执及跨命令唯一证据，不能靠今日 AP 归属或唯一名称。须用原 observation key（稳定 kind/ordinal）、原 AC、原有效绑定与签发见证；Parser 版本、摘要变化不能产生第二正式 ID。History 保留原观察；Current 仅已发布、原绑定与当前 revision 均核证时晋升。未确认/ambiguous 不发 confirmed ID、不清除既有有效状态。
4. **P0：产品边界全链验证。** 用隔离 VLAB 的新正式入口执行：普通 list/search/detail 与新建/退役/导入/通用采集均不访问 AP；AC Wireless 下只返回该 AC 核证 AP 及允许子资源；错类、错 AC、错局点、错误 source/generation、退役对象拒绝；合规 AP 历史仍可见。不能只看 Renderer 过滤或 HTTP。至少包含两条真实关系 G1 结构对账、原生 AC inventory 成功/拒绝/截断/取消/明确空、新证据冻结和光衰原始响应；报告明确哪些为合成负例、哪些为 G2 候选。不得直接导入旧 V2 根或伪造原始 AP 数据。
5. **需补齐（不阻碍设计准备）：** Radio/WLAN/placement 的事件时点证据、9001 用途、当前 AP 地址实测和历史拓扑、不同证据等级不能互相推断。保留 UNKNOWN 不构成虚构数据必须修复的 P0。若具体产品功能要求这些数据才能形成 confirmed 关联，则该功能的运行验收保持 NOT VERIFIED，不能降低其身份/归属验证。

## 四、复核方式与字节证据

以下附录为本轮对固定 Git blob 的实际 SHA-256 读取结果，不是磁盘数据库的重新读取；源码/文档行号均对相应 commit。A=设计候选；P=生产源码/测试源码静态核证；E=先前脱敏证据（G1 或资产结构/历史核证）。新 Product 与 Windows 无实测证据。所有真实数据只使用旧报告/脱敏 Git blob。

| ID | Commit | Path | Git blob SHA-1 | SHA-256 | Bytes |
|---|---|---|---|---|---:|
| A1 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `docs/architecture/netconsole-v2/ADR-FIT-AP-ENTITY-AND-EVIDENCE.md` | `02e222fad506a1005228005aec529e25581896dc` | `8d129cbd230ab5a30b7e512cd6cb11ce730dca5467f3ff50ac1095cb715f5834` | 20492 |
| A2 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md` | `52ec063dce626087deda55f7b030db29f36e0f85` | `e7fffae938899024956f1033df1f0de7392a61dee50f84e71c8eb6ddcb6a843d` | 13012 |
| P1 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/repositories/v2_integer_foundation.py` | `b5366feed553fd2446ab5f9f5179651855c2b033` | `f5546fcee4eca16b9e681bc57cf5549a556333995e15b67a4a1ba1d9e758aa39` | 188636 |
| P2 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/repositories/v2_persistent_fit_ap_discovery.py` | `10d5c2cc925d082e40a9a4b151c32f37ec360e52` | `07c0efa8670c17e6da039e56540cb113d6bc9e24f392c24839e07944a90362f9` | 11166 |
| P3 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/repositories/v2_persistent_fit_ap_resources.py` | `1889407f7576c43c92218b9a776ad801c69206b1` | `d3d163bd521305be24ddea807384ca964b9e706b842bee18cc219d163d768ad4` | 30838 |
| P4 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/application/rail_transit/v2_persistent_ac_resources.py` | `ed677509f13cf0e2c209b2e866e9458dd6fd43e0` | `75a3c2761ac6397b4e4cc8df6632764742499735be7d55ef3b86b54f49173178` | 36478 |
| P5 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/backend/v2_persistent_fit_ap_discovery.py` | `ec519ec18981197ae1520126b28fd2e78f3016ca` | `1fb311ff3f0760cdda9d173ea1f06731cac52fe21b5421c5d5e3bfa8f10e8246` | 20538 |
| P6 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py` | `4b0a993365e76ff349ba6e38934d919613ba873a` | `f1d821608a266a226c00ebf887bca62d6aa06cea1348ab6035d255556b6f7534` | 19989 |
| P7 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/application/rail_transit/v2_persistent_fit_ap_optical.py` | `dbfa270777541c3ab7b8ff88a59df3a157ca8179` | `a5005a37bd995c418ce20b86d5f7e4054f8d0eee68b9859f6c435d8d8268899f` | 25636 |
| P8 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/repositories/v2_persistent_fit_ap_target.py` | `fbfc578142f7868e77bc5d0055e4e116e84b3755` | `d04485900ba26ab5574a2f55f9bbffb5475a57b434286392aaf9cd54bcae139c` | 3367 |
| P9 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue` | `116492ef8e150ab7038be192f6ddc7b003a99756` | `9228dff69510f8e2fe5df8da2b3342ef975b05dbd08ec8fcee1760d0dfda3272` | 50218 |
| P10 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/backend/v2_persistent_catalog.py` | `202e567f8ce045cd003b08aa44c7d28862d6b8bc` | `7311bf1aca47ca7f55606ac785afdf78ad2b86b0ca559aef3508d765eb0fcbbd` | 446840 |
| P11 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `src/netconsole/backend/v2_product_runtime_ac_resources.py` | `e3da30470067c0da8e55456b5accb1e2088b46e0` | `63620ac410f5e8826be0112969173e58fd0ff7890ff697c0ae18a3ba1419d93b` | 52491 |
| P12 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `tests/test_d18_mesh_history_evidence.py` | `ae158af6d46d78f43bdc3872e50def02ef740817` | `a754d9ff623b63d93b2b5bedd21b79b2bb6ddf76123198d742c1545301535588` | 3885 |
| E1 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/fifth-phase/d17/D17-DATA-OWNERSHIP-VERIFICATION.md` | `f5ed0cc672fabf8815a7a5ed22c6235400c46534` | `71759a7ef6de47fd7d74d015ac22d514b49cedddc6af22d7bdaf88488ce3ee0b` | 5713 |
| E2 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/samples/G1-D19-AC-09-TWO-FITAP.json` | `6c1fe2c85438f177fcd1b666080722f591c76828` | `6f2a280e6b0423215c3329e5d0f4136c58408bfb13d9b512d19545c648cb4036` | 650 |
| E3 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/samples/G1-D19-AC-10-TWO-FITAP.json` | `4196fc6c971c81502df846028e924c74b1f95f80` | `313eddf724934c9b02882d5df0e3c1de4d2d61cee112673b145fd7bf6f9c5d7c` | 650 |
| E4 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/DOT-D18-MR-MESH-DATA-QUALITY-AUDIT.md` | `b0d2d324a8fdfcd0dab4e1823702a43a5c62ce21` | `16d07c52447af619d5da2faafa21c50227e116192e401e3125f0983d9e70b14a` | 10486 |
| E5 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json` | `3c88a8620d9d8448c52438f6418546230f6cc8f9` | `2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191` | 90382 |
| E6 | `a0a3a741cea7faa374a11d1de2abb6847ddae7bc` | `dot/reports/d20-pre/D20-PRE-D19-GOLDEN-INTEGRATION-MATRIX.md` | `edf06be181581f09c993828c2cae3a3c992c1038` | `5741a8a735f04d395a475664b1511045780364082cdc799632396f9c1673b0d6` | 28697 |
| E7 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json` | `0df851f6c694bd41d54fc6ba175521b6ff0becc3` | `77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba` | 40869 |
| E8 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d18/D18-MR-MESH-EVIDENCE.json` | `ee5d9c90febadee486830128d8eb28f0924adce4` | `59f4e57fbc7323af29b5cdb9fc3bbe3d8a153e97e444f1029add8e9946d375a5` | 22401 |
| E9 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d18/D18-RELATION-SAMPLES.json` | `8d4074aef66ba33c8a2c9191f6c5928ba79eb5f2` | `5c977495c625d16e2129a591b8bf9610378e3e81b2ea6e2bfcf66e247cb4c8dd` | 26194 |
| E10 | `3ace2693f1a05231feac9c35976a32c3235f1d89` | `tests/fixtures/d18_history/manifest.json` | `11f718a6c63c4896e8b1a453aa2e35d05fc96012` | `bd43b30743573b2b7576558a0ca0fc04f32468748b5d53729477898ae36e0eb8` | 789 |
