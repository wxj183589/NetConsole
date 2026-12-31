# D22｜Golden 覆盖与精简身份模型的 Product 验收映射

**交付结论：PASS（既有 Golden 证据适配预核）；完整新 FIT-AP Schema 及四库 Product 验收 NOT VERIFIED；G0 19、G1 21、G2 0。** 资产足够建立关系/Parser/UNKNOWN 断言，不足以证明独立表、身份域和 Windows 产品已经交付。

## 1. 固定证据与本轮变化

- 实际源码基线 4bde678191d2451ed9ec055d6448d7e710719b84。与 D21 固定源码 3ace2693f1a05231feac9c35976a32c3235f1d89 比，Git diff 仅有 docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md 修改（0522779941a99032ec3f4b8218125269c7de8ed4 与 4bde678191d2451ed9ec055d6448d7e710719b84 两文档提交）。本轮仅核相关 Git 对象及既有报告，不重复 D21 详细 hash 扫描。
- D21 证据提交 8e1fba87491efd8f8f55ffcce0c62656b03fac02，dot/reports/d21/D21_GOLDEN_PRODUCT_ACCEPTANCE_MATRIX.md，SHA-256 75e92cc0b7d504aef4eb6531701f483638d3b80d7ec4b950df723078c98824b9；D21 既有核证 40/40 原脱敏 Git blob，D19 清单 23/23、D20 PRE 7/7、主线 7/7 直接纳入 fixture 原字节和来源 SHA 一致。引用既有结果，不重新全量核对/解析/扫描。
- 源证据 d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json（固定摘要 2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191），D21 逐条 40 ID / grade / 核证字段 / UNKNOWN / SHA 均原样有效。D13 的 9,693 条结论只引用，不重跑。
- **D22 最新决议**：普通 devices 与独立 fit_ap_devices 两张业务实体表，各自独立正整数键；跨实体引用显式携带 (site_id, target_kind, target_id)，保留源/任务/会话等既定作用域；不要求跨类型裸数字全局唯一。跨类型可重号，拒绝裸 ID 猜类型。旧 D20/D21 的统一身份签发/CONTROL 复杂方案被本轮用户范围取代，不再作为交付门禁。冻结样本不改，不建立 identity registry、复杂 CONTROL、DHCP 地址周期、旧历史迁移或兼容层。ROG 按批准流程在隔离空库实施四库。本轮不运行 DDL、Product、原始数据库/Raw 或故障注入。

## 2. 当前源码与新目标差异

| 固定源码行位（4bde6781…） | 当前边界 | D22 新目标断言（未执行） |
|---|---|---|
| src/netconsole/repositories/v2_integer_foundation.py:1375–1398,1439–1447 | devices 仍允许 kind=fit_ap；fit_ap_ac 两端 FK 到 devices 且 AP/AC 数字不等；source binding 单一 device_id | 普通、AP 各自独立表/整数，相同数字跨类型合法；AC parent 种类必须 ac，AP 是 FIT_AP；用 site/type/id 和正确父 FK 读取，来源 local binding 含实体域，普通设备 API 不写 AP |
| 同文件 297–339 | admission/History 共用裸 device_id/address_id/role；SYSLOG 五个设备作用域字段允许 NULL | 有实体目标必须显式 site/kind/id；site-scope SYSLOG 是站点范围，不伪造 AC/AP 或普通设备 ID，不以 0 占位，保留不适用实体/地址字段为空。Tasks 目标、Raw receipt 和 History 一致 |
| 同文件 1139–1155,1228–1253 | optical Current 强制 address_id；AC inventory Current/Facts 针对 AC 采集目标 | 光衰是 FIT_AP subject，核证 AC 归属/观察出处；AP 通过 dis wlan ap all 获得当前 IP，直接连接使用已核最新观察，不从 IP 推断 ID，不造 AP address_id/role 或 DHCP 历史；一 AC 清单为真实任务，不按 AP 行虚构任务 |
| src/netconsole/repositories/v2_persistent_fit_ap_target.py:11–34,37–65 | 旧目标强制 AP 与 AC 数值不同、SourceDeviceKey 同代、AP address_id/role | 新目标类型不依数字互斥；DEVICE/AC 7、FIT_AP 7 合法，由 typed target 和 repository 正确解析；采集 AC collector 与 AP subject、Task/Session/Source/Generation 上下文不混淆 |

当前代码仍是旧混合模型，不能因 D21 有回归而宣布新分表或 typed target 已接管。B215/B216 未实施 CONTROL/统一签发已不属于 D22 范围；普通/无线实体隔离、Raw-first、停止恢复、历史冷读及一致性继续保留。

## 3. 现有 Golden 类别与新模型对应

40 份样本全部从 D21 矩阵继承，类别数不变。每类完整 Expected、样本定位及 SHA 见第 1 节固定报告及 manifest；以下测试映射为设计准备，不是执行结果。

| 类别 / grade / 数量 | 既有可核证事实 | 新实体域 / 业务断言 | 四库、证据断言（待 ROG） | 仍 UNKNOWN / 缺样 |
|---|---|---|---|---|
| W：WMESH G0 ×16（旧14+新2） | H3C header、事件类型、RSSI/peer 原字段、缺失 sentinel/NULL；D13 已完成 | 允许站点接收与未核 AP 观察，不能按名称、IP、MAC/序列号或当前地址生成 FIT_AP ID；不可用 local 替历史 peer | Task 原 run/session/site；Raw receipt 原 scope/source/generation；Facts/History 原状态与时间语义；核证后才按 type+id 读 AP Current | 未证真实 AP 身份/历史位置、新 Schema、Radio/WLAN 父链；非 AC 清单 Raw |
| M：offline MESH G0 ×3 | ACTIVE、Standy→STANDBY、LinkCnt=0、local/peer 成对指标与时区缺失 | radio 数值是协议内观察属性，非 AP 主键；MR/AP 独立 typed reference，未知实体不得签发或填造 | 原 Raw 摘要、记录定位、Facts/History 角色，0 观察不造有效链路，Current 和历史分离 | 真实 AP/Radio/历史站点、完整会话、timezone、Radio/WLAN 层级未核证 |
| A：AC/AP 归属 G1 ×2 | 单 AC 两个不同 FIT-AP，父关系、资源物理证据一致、独立子资源不进普通目录（脱敏源关系） | 普通 AC 一行、独立 FIT_AP 两行；typed id/FK/site 范围，不要求 AC/AP 数字不等；普通 CRUD 不返回 AP | AC 发起真实采集，AP 为 subject；任务/Raw/Facts/History 保留 AC 与 AP；Current 只写对应 AP | 未证 V2 新整数、真实 AC 命令、AP Optical Raw、Radio/WLAN 资源原始返回和退役；G1 不能造 receipt |
| H：同物理身份历史观察 G1 ×6 | 同 MAC/SN/AC 的两次观察，属性差异不等同新硬件或替换 | 仅支持强证据同实体/AC 关系；不以 IP 当身份、不为每次变化新建 AP，不新增 DHCP 周期；新模型 AP table id 由新库分配 | 保留源证据和 observation；正式采集每次 dis wlan ap all 得当前 IP，不伪造原 Raw/历史地址周期 | 新库实际 ID、租期、历史有效区间、替换/退役、Product 均未知；本轮不研究地址周期 |
| O：online peer/local G1 ×4 | local candidate 0/1/2，peer 0，unresolved 等原值 | local 命中不代 peer；明确 site+DEVICE/FIT_AP 两实体域，UNKNOWN 保留未决 | History 保留 local/peer/status/reason；现时 AP/AC/Radio 不填历史 ID；未确认不覆盖 Current | 在线协议原始字节、事件时 local/peer AP 和车辆位置未核证 |
| F：offline 关联 G1 ×9 | 原 stored matched/ambiguous/unresolved、reason presence、alias candidate、三项 raw anchor 摘要 | 不由派生候选、当前唯一 alias、历史 IP 或同数字推 typed identity；matched 不直接升为已证 AP 或位置 | 原 source/Task/Session/History 关系字段、status/reason 与 locator；证据绑定仅在 Raw 存在时建立 | event-time AP/Radio/AC、历史站点/区间、未上传 Raw 字节，不造 receipt |

数量：G0=16+3=19；G1=2+6+4+9=21；总数40、G2=0。D17 两线真实静态归属（杭9 普通117 / AP683；杭10 普通76 / AP950）可用于独立 VLAB 关系验收，不能将快照统计等同 Product 表/父链/事件/身份已落地。

## 4. 第一轮 ROG Product 最小测试组（全部未运行）

编号对应未来合成结构/负例，非新增真实样本。不要求 CONTROL 头、外部锚、跨根接管或分布式回滚协议。

| ID | 断言 | 现有支持 | 证据状态 |
|---|---|---|---|
| S01 | 空库 devices 与 FIT_AP 各自自增为同整数（如7），(site, DEVICE, 7) 和 (site, FIT_AP, 7) 在普通列表、AC 子资源、Current/Tasks/History/Raw receipt 全程不交叉；裸号/错误类型/其他 site 拒绝 | A 的独立实体与 parent；D17 两线计数 | 新 Schema + Product 真实读写待证；NOT VERIFIED |
| S02 | AC 属普通 device subtype；普通 CRUD 不读写 AP；AC/AP 严格父链，跨 AC/site 误操作拒绝；退役保留历史/Raw、AC 退役不删子 AP 历史 | A + D17 | 真实跨 AC/换机/退役未证；NOT VERIFIED |
| S03 | Radio/WLAN 有已证 AP parent、资源域或专属表键，同 radio_index/SSID/name 不同 AP 不混合；UNKNOWN 不能把 local/peer 对调 | M 与 O/F | 缺真实 AC AP Radio/WLAN 原始命令和父链；NOT VERIFIED |
| S04 | dis wlan ap all 完整/合法空/失败/截断/取消分别产生真实观测，AC collector、AP subject 分别明确；Raw envelope + Task/Session/源 + parser 结果完整对应，不减少采集范围和数据量 | A 只支持静态关系、W/M 只支持各自 parser | 缺 AC 完整原始命令/profile 必要身份；NOT VERIFIED |
| S05 | FIT_AP optical 为 typed AP id 与正确 AC；最新 IP 由已证 AC 清单得，缺观察不借普通地址/新建身份。Raw/Facts 正确更新 Current/History，失败保持旧 Current | A 只支持父链 | 无新模型真实光衰 Raw、结果/时间及四库对应；NOT VERIFIED |
| S06 | SITE_SCOPE SYSLOG/offline MESH 不造假 device/AP 目标；实际 subject 有证才入 typed id，UNKNOWN/NULL/离线值保留，未确认不覆盖 Current | W/M、O/F、D17 SYSLOG 五NULL勘误 | 正式新模型 admission/History 与异常停止/重启待证；NOT VERIFIED |
| S07 | AC/AP/普通采集与观测目标明确，Raw 先封存，receipt 绑定准确 hash/locator、typed target/site/Task/Session/源；Facts/History 精确归属，同 receipt 重投影不重复、Current 只有效观察；正常停止/排空、新进程冷读、资源释放 | W/M parser/原摘要、A/O/F 语义负例；D21 七份主线夹具只证代码存在 | 新库正式持久化、异常恢复、Windows 原生运行证据缺；NOT VERIFIED |

## 5. 最终证据门槛

- tests/test_d19_g0_parser_regression.py:19–50,53–86 纳入5 G0；tests/test_d18_mesh_history_evidence.py:17–29,32–51,54–75 纳入2 G1。最新基线相对 D21 两者无变化。前者 parser 字段/fixture bytes；后者明确独立合成 V2 fixture，非现场 Raw。D21 已核7/7字节，本轮未重复运行。
- 缺真实 RFC5424（禁止改写 RFC3164 伪造）、完整 AC 原始命令及身份回执、新模型 FIT_AP Optical 原始回显、Radio/WLAN 实测及事件时父链，均 NOT VERIFIED。历史关系保持 UNKNOWN，不阻塞空库独立实体设计但阻止宣布相应真实 Product 验收。
- ROG 验收提交实际源码 SHA、独立新库、正式 GUI→IPC→后端/任务→Raw receipt→Static/Dynamic/Tasks/History/Facts 全链路；按 site/type/id 冷读对账，含同整数不同实体负例、停止/排空/资源释放、Raw 完整、Fact/History 不重复、Current 不被旧结果覆盖。Windows 原生与进程释放证据实际取得后才能授予对应 G2。
- 本轮不重建正式数据根、不执行 Product、不改生产代码或 DDL、不创建任何样本/fixture。**G0=19、G1=21、G2=0；可准备 Parser、身份域和关系验收，不宣称 D22 新 Schema Product 已完成。**
