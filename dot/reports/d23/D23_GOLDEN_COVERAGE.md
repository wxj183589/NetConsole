# D23-04｜Golden 覆盖准备（复用 D22，不重新扫描）

**状态：READY_CHECKLIST；正式候选验收 NOT VERIFIED。G0=19、G1=21、G2=0。** 本轮没有创建样本、重跑 D13、Full D17–D22、解析器或 Product。将已有 40 份数据与候选实施后实际验证要求对应，不提升样本等级。

## 1. 来源、完整性和新旧边界

- 源 `49eaf964be63fcf5d14dbf27a6e9b3a346222147:dot/reports/d22/D22_GOLDEN_COVERAGE.md` SHA-256 `9e2b56f64854fcb56afc35e16ed276afa475da447fd5e441189854b5cd6880f3`；本轮用 Git blob 原字节核对该报告。D22 已从 D21 继承全部40项；D21 原报告 `8e1fba87491efd8f8f55ffcce0c62656b03fac02:dot/reports/d21/D21_GOLDEN_PRODUCT_ACCEPTANCE_MATRIX.md` SHA `75e92cc0b7d504aef4eb6531701f483638d3b80d7ec4b950df723078c98824b9`。D21 曾核对40/40样本、D19 23/23、D20 PRE 7/7、主线7/7实际夹具字节；不重复每样本读取及原始扫描。
- D19 原 manifest 位置 `d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json`，已核 SHA `2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191`。Expected/verified_fields/unknown_fields/limitations 保持 D19/D21 原义，禁止为了候选测试修改真实期望。
- 最新首次回读 nc-v2 `b79cd3d007f6d615e7b3121d18fc2a1e10bfac16` 仅 AC 并发停止和索引恢复测试修改，无生产 Schema 增量。现有主线测试资产 `tests/test_d19_g0_parser_regression.py` SHA `2ba673b88df6995bdcf13ce3b18765a6e2c38e551f9f1172b698ae65eb662c0e`（5 G0）；`tests/test_d18_mesh_history_evidence.py` SHA `a754d9ff623b63d93b2b5bedd21b79b2bb6ddf76123198d742c1545301535588`（2 G1），相对前轮未改。仅测试资产存在，不报告本轮 PASS。
- W329 `178f9914207b1a723ffeea1203a9143502e9f398:W329_TEST_REPLACEMENT_MATRIX.md` SHA `52ea9b23a75bea20af739be103517c8d1fd422b400de3e9fa6f3e9e5d6b23851` 的旧混合模型 fixture 应适配为正式候选的独立业务表。用户最新边界：不做 DHCP 历史/改址周期研究、不恢复旧 UUID、不做 V1/V2 历史迁移、不构建统一全局编号/CONTROL 复杂设施。保持必要真实 Raw/History 语义。

## 2. 真实资产归类与未来映射

| 类别（D22 继承） | Count / grade | 可核证 Expected | 适用于候选的测试 | 不可推断/缺样 |
|---|---|---|---|---|
| W WMESH | 16 G0（旧14+2） | H3C 头和事件类型、原 RSSI/peer、缺失 sentinel/NULL；D13 已做，不重跑 | 站点级 receiver、原事件时间/接收时间各保留、typed AP 仅有证据才绑定、未决不晋升 Current | 实际事件时 AP/车辆/Radio/拓扑、新 Schema 的关系未知 |
| M offline MESH | 3 G0 | ACTIVE/Standy→STANDBY、LinkCnt=0、成对指标，时区缺失保持未知 | raw locator/record 解析，local/peer 不混淆；radio-index 是观察属性，不是 AP 主键；零状态不虚构在线 | 完整实测 Radio/WLAN、历史父链、时区未知 |
| A AC/AP 归属 | 2 G1 | 同 AC 两个不同 AP 的脱敏源结构、物理证据/父关系 | AC=DEVICE，FIT_AP 独立表、parent FK、typed/site 边界；允许同数字，普通 CRUD 不操作 AP | 完整真实 AC 命令、最新 IP 捕获、正式 AP optical/Radio/WLAN payload 缺 |
| H 同实体的历史观察 | 6 G1 | 同 MAC/SN/AC 的两次观察属性差异，强证据支持原关系而不是仅用 IP | 身份不取 IP/名称，正式 AC 观测最新 IP 是属性；缺证据不自动换机或新建；不研究地址周期 | 真实替换、退役和新库 ID 未核证 |
| O online peer/local | 4 G1 | peer 候选0，local 候选0/1/2，原未决状态 | AP/普通设备域明确，原 local/peer/status/reason 原样；不可用 local 命中替历史 peer | 在线 Raw 及事件时位置/车辆/Radio 未核证 |
| F offline 关联 | 9 G1 | stored matched/ambiguous/unresolved、reason、alias candidate、三项 raw anchor 摘要 | 当前唯一 alias 不保证历史已核证，原 source/session/status/locators，未核证仍 UNKNOWN；只有确切 raw 才绑 receipt | 原始未上传字节、历史 parent/拓扑不可推断 |

合计 19 G0、21 G1、0 G2。D22 两站 1826 静态结构、1633条归属只用于隔离真实数据**分类和关系**。不是 Golden 新增项，也不证明 Product 采集状态。D22 四库44项明确合成，禁止记为现场数据。

## 3. 待正式候选的测试替换策略

1. 固定正式候选 SHA、schema version、入口、隔离测试根及 source manifest hash。先确认 D23-02 通过候选检查，禁止用 D22 旧试验 DDL 伪装新候选。
2. candidate adapter 仅按 ROG 已批准入口/API 或候选工具在隔离新库写入脱敏结构；数值重叠属于合法，不用改旧测试 ID 规避。普通与无线两条业务 API 都需正负例，检查相同数字、错误域、跨站、AC/AP 错父关系，真实实体关系与临时匿名映射一致。不把普通操作传错型的请求静默转成 AP 操作。
3. 复用 W/M G0 原字节及 Expected 做 parser 测试；一次 AC 任务/多条 AP 事实的主体与对象分离；G1 A/H/O/F 做原归属和 UNKNOWN 负例。如果需合成补充（例如有意同数字的两表、父链错误），明确 TEST_ONLY、和真实资产分开，不能用假光衰或虚构 Radio 数据填真实空白。候选运行中对应实际数据未观察则标为 NOT VERIFIED。
4. CT/History 的 typed target、Raw locator/receipt/hash、Task/Session/Source/Generation、原 AC 从属、合法站点 SYSLOG 空项、重复投影和冷读取证单独验。精确 Raw SHA 必须来自实际已获取表示层；已解码命令文本不得称为网络原始 packet。全链路通过之前不得从 G1 提升 G2。
5. W329 旧 fixtures 中 `register_device(kind='fit_ap')`、`devices WHERE kind='fit_ap'`、旧 `fit_ap_ac` 混合键、旧 UUID 运行依赖都不能作为 fresh V2 通过证明；旧测试只作为工程回归背景，不擅自删除和重写。ROG 明确新 AP 专属 Repository/typed path 后迁移适用的有效语义断言。本轮未改代码。

## 4. 各级证据能力

| Grade / evidence level | 当前 |
|---|---|
| G0/G1 证据准备 | 40 份源资产继承，保留 SHA/UNKNOWN，READY_CHECKLIST |
| DATA_ADAPTATION | D22 结构原型已核；候选未运行 |
| ISOLATED_DATABASE | D22 原型 PASS；FORMAL CANDIDATE WAIT_SCHEMA_CANDIDATE |
| FOUR_STORE_CONTRACT | D22 合成44/44 PASS；候选四库尚无运行证据 |
| PRODUCT_PERSISTENCE | NOT VERIFIED：需正式 API/Owner/Task→Raw→Facts/Current/History 与冷读 |
| WINDOWS_PRODUCT | NOT VERIFIED：实际 Windows 原生产品、停止、排空、重启、进程资源释放 |
| FIELD_VERIFICATION | NOT VERIFIED：真实 AC/FIT-AP/光衰/Radio/WLAN 及现场条件，RFC5424 真实样本亦缺（不改写 RFC3164 冒充） |

这些级别可独立报告；不自动跃迁为更高一级。正式候选前只交付映射与核验工具，正式 G2 授予仍由 ROG 实跑和授权后逐样本核查。尚无候选便不创建所谓“正式”DDL，不擅自执行任何破坏性操作。
