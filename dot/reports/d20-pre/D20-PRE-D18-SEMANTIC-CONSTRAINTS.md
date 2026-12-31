# D20-PRE-02｜D18 真实数据语义约束与 Product 证据边界

**状态：PRE 完成（SEMANTICS VERIFIED / HISTORICAL RELATION PARTIAL / PRODUCT NOT VERIFIED）；D20 未执行。** 本报告为 ROG Product 验收前准备，不是 G2，不宣布真实设备或生产四库验收。

- 第五阶段固定证据 commit：`d86cf8040734bf9f3c228eec638491f8c60eccb3`（D17–D19 的已推送证据，当时源码基线 `4e326890e7ac56a7f28178f9f6d227afa01e189b`）。
- 本轮静态对照源码：`cc3063967381ad9603ef76c0c6391deb5fa0f115`。只读 Git blob，不打开原始 V1 数据库和日志，不重扫 E:/1、不做全量复算、不修改源码、正式 Schema 或任何运行库。以下数据计数引用已核证 D18 输出，而不是本轮新跑结果。
- 真实数据证据的用途是定义业务及负向断言，不能凭 V1 历史关系自动生成 V2 整数实体、AC 归属或历史时间范围。不得恢复旧库兼容/迁移。

## 1. 真实资产可用与不可用的身份事实

| 领域 | 已核实（可作 D20 对账约束） | 不可由该资产推出 |
|---|---|---|
| 在线 MR 141,743 行 | 杭9 32,242，杭10 109,501；stored snapshot/session 引用、source、AC 时间及 link/snapshot revision 对账零不一致；peer/local MAC 角色属于采集记录 | peer AP 真实身份、历史 AC owner/Radio/拓扑；当前名称或 alias 不能回填。 |
| 离线 MESH 1,166,337 行 | 24 库原 D18 已做逐行 source/sample/session 关联及 radio/peer/time 对账，零不一致；保留原始文件/行号/偏移（可用时）与收据 SHA | 有效历史 AP/Radio observation、设备时钟真值、历史站区间；完整 Product 业务运行及数据库持久化。 |
| D17 静态实体 | 杭9 117 普通设备（含 3 AC）+683 FIT-AP；杭10 76 普通设备（含 3 AC）+950 FIT-AP；现有副本中对应 AC 关系完整 | 当前旧混合表不能自动代表新物理表已设计/验收。9001 AP 缺 AC 且无站点 profile 只作反例，不删整数身份、不伪造关系。 |
| D13/F200 | 已在固定修复版 9,693/9,693 正确解析真实 H3C 年份与主机名、WMESH 专用字段不变，原始 SHA 不变；旧 Facts 两布局兼容按该轮证据 | 不能把纯 Parser / 隔离行验证转化成 Product 用户入口、Task stop、持久化及重启冷读的 PASS。 |

**AP 身份与观察角色分离**：采集目标（AC 或 MR）、peer AP 候选、local Radio/接口、资源项、历史关联均不得用同一个字段承载。AC 管理目标不等于观测成员 AP；MR PRIMARY/BACKUP 地址身份不等于 peer 无线 MAC。历史采集来源及角色须固定，不能根据当前 IP、显示名称或最新 AC 关系覆写旧观察。FIT-AP 仍应为独立实体与 AC 从属关系，公共整数 ID registry / typed target 由 ROG 决策；本报告不批准公共四库契约。

## 2. 真实负例和 UNKNOWN 保留条件

| D18 来源/状态 | 明确证据 | D20 应执行的断言（候选断言，非已运行） |
|---|---|---|
| 杭10 unresolved / 空原因 244,343 行 | 全部当前唯一候选，但仅 H3C derived alias；source mapping=unknown，无当前实测或历史同时间 Radio | 不得仅因唯一 derived 或 alias 的 exact 标记升级 matched；历史身份/拓扑 UNKNOWN，旧空原因保留为原始事实。新投影可表达 LEGACY_REASON_MISSING / SOURCE_MAPPING_UNKNOWN（名称待 ROG 确定）而非填造。 |
| 杭9 ambiguous / duplicate_exact_alias 1,349 行 | 全部多候选 derived，并存在物理 MAC 与序列号冲突；0 唯一最高数值优先级候选，0 唯一实测 Radio 候选 | 保留 AMBIGUOUS；无自动优先选一、名称去歧义、因同 AC 强制合并。 |
| 杭9 unresolved / exact_alias_not_found 3,015 行 | 无当前候选；无历史 Radio 观测 | 保留 UNRESOLVED；无候选不代表设备不存在或已退役。 |
| 杭9 77,918 + 杭10 839,712 = 917,630 matched | 存储 AP MAC/名称与当前唯一候选一致，全部 derived-only；当前/历史实测 Radio 不存在；源站点及区间缺失，局部源映射仍 unknown | 保留已观测字段与候选关系，禁止当作事件时间真值、真实拓扑或完整解析。站点/区间/历史关联 UNKNOWN。 |
| 在线 peer 无别名而 local 有候选 141,705 行 | 杭9 32,204，杭10 109,501；全部在线 peer/local 候选交集及有效 MAC 同值均为 0 | 不能把 local 实体（或当前 AC、车辆 MR 名称）推定为 peer AP；只提交相应角色的事实或 UNKNOWN。 |
| 杭10 305 个 peer MAC 键存在多种存储状态 | observed across historical data；同名/多 MAC：杭9 154、杭10 423 个名称组；在线亦有同 MAC 多名称 | 不用当前显示名或 MAC 单键对历史状态整体重写；跨 file/session 要有精确源键和时间有效证据。不能直接认定同一物理设备同一时刻发生冲突。 |

身份状态应独立于 Parser/data_quality 与 topology 状态。即使 Raw 内容正确、Parser PARSED/PARTIAL、候选唯一，也不等于实体身份/拓扑 VERIFIED；UNRESOLVED 或 AMBIGUOUS 不得因此抛弃有效观察、伪造 ID、删除实际 Raw。若实际无受支持值，使用正式契约允许的 UNKNOWN/NULL，不填 0、空字符串或当前时区冒充真值。

## 3. 样本与负例执行次序（引用 D18/D19；不实际重放）

| 示例 | 证据层级 | 期望验证范围 |
|---|---|---|
| D18-OFFLINE-09-01 / 10-01 | 源 DB 行 + 唯一源文件/解压字节 SHA、offset 对行号、peer token 匹配 | 已存 matched 及候选字段可核对，历史 identity/Radio/topology 仍 UNKNOWN；不是全量 Raw 复测 |
| D18-OFFLINE-09-02 | 同上 | no candidate 的负例；有效 Parser Facts 与 Raw 仍可留存，不造归属 |
| D18-OFFLINE-09-03 | 同上 | duplicate_exact_alias 负例；保留不同物理 MAC/SN 的二义候选 |
| D18-OFFLINE-10-03 | 同上 | blank legacy reason / unique derived 非唯一实际历史证据；不升级 matched |
| D18-OFFLINE-10-02 | DB 行 SHA + source manifest/offset，既有隔离 Raw 无 SHA 对应项 | 仅 G1 关系语义，原始字节 NOT VERIFIED；不得用作 Raw byte replay |
| D18-ONLINE-09-01/02/03、10-01 | DB 行 SHA + snapshot/session opaque ref，无码流 Raw locator | local 有/无/多候选、peer 无候选；禁止 local/peer 误替换。仅 DB 记录层 |
| D19 新旧 Golden | 固定第五阶段 manifest；G0 19、G1 21、G2 0 | G0 Parser/byte，G1 已验证字段及 UNKNOWN；Product 重启冷读前均不升级 G2 |

真实资产仅 5 个离线代表行具备 D18 byte slice 核证，不得声称全部 1,166,337 条 Raw 已逐字节复测。原始现场资产未上传；D19 脱敏 Golden 必须复核 raw/source 哈希、verified_fields 和 unknown_fields，不把哈希 opaque reference 当作设备 ID 或行内容。

## 4. 最新源码静态边界（cc306396；只读核证）

- `src/netconsole/repositories/v2_persistent_ac_mesh_link.py:20` 的证据列显式同时含 peer_mac/local_mac，81/109/129/131 行存在任务与 session identity、History identity 和 duplicate/conflict 检查。这提供角色分离、持久化防冲突的代码锚点，但不证明所有 D18 现场负例均通过正式 Product 路径。
- `src/netconsole/repositories/v2_persistent_mr_mesh_link.py:22,38,129,165,186,275,282-309`：观察数据包含 peer_name/peer_mac/bssid/interface/receipt_sha256，要求 exact integer MR identity/address role；admission、History、Current source/claim 字段独立。此处采集目标为 MR，不应被 peer MAC 替换。
- `src/netconsole/services/online_mr/v2_native_mesh_projection.py:43`：projection 读取 peer_name、peer_mac、bssid 等实际观察字段；`src/netconsole/services/local_network_services/v2_syslog_radio_event.py:113` 包含 PARTIAL 处理。不能用静态字段存在证明跨文件历史映射成功。
- `src/netconsole/repositories/v2_integer_foundation.py:1375,1394-1408`：仍有 devices 表、fit_ap_ac 的 fit_ap_id REFERENCES devices(device_id)、fit_ap_segments 引用。现版没有取得新独立 FIT-AP 实体物理 Schema 的验收；D17 的 A/B 契约待 ROG 明确批准，不能提前重建正式库。
- 旧 `ap_identity/query_service.py` 等仍在仓库出现 exact_alias 的字样；本轮未执行该路径，不认定旧服务为正式产品依赖，更不把存在 legacy 代码等同完成新契约。

## 5. D20 Product 签收必须验证什么

| 链路 | 验收的最低留档及必要反例 | 当前 |
|---|---|---|
| 入口/身份 | ROG 固定完整源码 SHA、Product build、独立测试根及 site ID；真实 Electron GUI 发起采集，记录 Static owner/typed target/版本。无 AP owner、错误 AC、错 type、跨站、同数值错身份必须拒绝。 | WAIT_ROG |
| Task/Raw | 实际 Task/Session/source/generation/角色及 scheduler receipt；原始 bytes size + SHA，失败/取消保留证据；重复相同 receipt 幂等，冲突 payload SHA 拒绝。 | NOT VERIFIED |
| Facts/Current/History | 按 D18 row-level expectation 审核上述正反例；Raw→Facts→History 的 source ref/offset、identity/source/time 一致，UNKNOWN 保留；stale/失败/取消不得覆盖有效 Current；History 不得受新 AC/名称改写；站点级 SYSLOG RAW_ONLY 的允许五字段 NULL 不误判。 | NOT VERIFIED |
| stop/故障恢复 | 正常 stop/close/archive 后 queue drain、WAL/连接/线程/Socket release；故障注入 raw 写失败/DB commit busy/stop unconfirmed/异常退出，恢复时无双写、无途中幽灵成功、无 Raw 丢弃。 | NOT VERIFIED |
| 新进程冷读 | 新进程、同独立数据根重新进入正式页，按 Task/Session 及设备角色读回；原始 SHA 不变、历史映射/历史 UNKNOWN 不随当前数据变动；日志与实际 DB 只读对账。 | NOT VERIFIED |

ROG Product 提交报告要求：正式入口可核实（截图/日志/录屏按需）、实际运行版本与测试根、每个样本完整 SHA-256 与 ID 绑定、任务生命周期证据、Raw/Facts/Current/History 真实写入与新进程冷读、终态及 resource release。Dot 后续 D20 只核验送达材料，不代替实际 Product 测试。任何需要修改身份、历史映射、四库公共契约的方案仍由 ROG 决策。

## 6. 可追溯证据（本轮 git show 直接读取 blob，SHA-256 精确字节）

- `dot/datasets/fifth-phase/d18/D18-MR-MESH-EVIDENCE.json`：`59f4e57fbc7323af29b5cdb9fc3bbe3d8a153e97e444f1029add8e9946d375a5`
- `dot/datasets/fifth-phase/d18/D18-RELATION-SAMPLES.json`：`5c977495c625d16e2129a591b8bf9610378e3e81b2ea6e2bfcf66e247cb4c8dd`
- `dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json`：`77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba`
- `dot/reports/fifth-phase/d17/D17-FOUR-STORE-REFERENCE-MATRIX.md`：`300e7675400f830e3c7b31d11b46c1d799c29ac42657e6fb8dcf90b07e1ec5cd`
- `dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json`：`2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191`

**最终：D20-PRE-02 已完成；语义证据可用于构造断言，源资产关系 PARTIAL，G2=0，D20 WAIT_ROG。**
