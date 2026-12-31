# D22-03｜四库独立 ID / 类型化引用隔离验证

**结论：PASS，44/44（15 正向、29 反向拒绝）合成契约断言。本轮非生产实现、非真实数据采集验证、非 Product/G2。**
当前基线 `nc-v2@4bde678191d2451ed9ec055d6448d7e710719b84`（父任务 GitHub 回读，子任务使用固定 Git blob 检查）。本轮按用户最新决策验证独立 `devices.device_id` 与 `fit_ap_devices.fit_ap_id` 整数主键、允许数字重叠，以 `(site_id, target_domain, id)` 明确引用；没有统一 ID 登记器、复杂 CONTROL、多根签发或 DHCP/历史迁移。普通设备、AC、FIT-AP 的真实业务接口仍待 ROG 适配。D22 的真实拓扑全量映射由父任务独立核证，本报告不重复分析或复制任何真实现场数据。

## 一、证据与方法

- 主线静态源码：`src/netconsole/repositories/v2_integer_foundation.py:297-339,1139-1166,1228-1253,1375-1398,1430-1447` 仍为旧共享 devices 与普通地址/来源绑定，SYSLOG 站点任务特例五项 NULL 合法；`src/netconsole/repositories/v2_persistent_fit_ap_target.py:12-63` 旧 AP target 强制同源 generation、AC/AP 数值不相等及 AP 静态管理地址。这些旧约束不能直接移植到允许重号的新模型；尤其必须删除仅比较裸 ID 的拒绝逻辑。固定 SHA `4bde678191d2451ed9ec055d6448d7e710719b84` 与 `3ace2693f1a05231feac9c35976a32c3235f1d89` 的新增为设计文档，当前不是新 schema 实装。
- D22-03 在独立、随机命名、全新文件夹中用 Python 3.13.9/SQLite 3.50.4 创建 4 个实际 SQLite 文件：static/dynamic/tasks/history。文件不是正式 DB 副本；全部实体、序号、source/generation、事件、Raw 均为明确 TEST_ONLY 合成标记。未创建真实站点/真实光衰数值/RFC5424、AC 原始命令或现场 Radio/WLAN 数据。Raw 文件仅固定合成文本 marker，用于 hash/locator/receipt 的引用验证，**不是设备报文**。
- 每个文件含 `site_meta(site_id,domain)`；Static 两张各自 AUTOINCREMENT 主键表，第一条 AC 和第一条 AP 均实际生成 ID=1。Raw 文件单独保存；history receipt 存文件名、长度、SHA-256、完整 task scope，fact 引用 receipt SHA+task+ordinal；Dynamic 以 `site/domain/entity_id/kind/radio_id/wlan_id` 作为示范唯一键（不含 IP）。
- SQLite 单库 FK/PK/CHECK 验证本库完整性；四个物理 DB 之间不存在跨文件声明型 FK，使用明示 Python 验证函数在 INSERT 前查询 Static/Tasks/History 的 typed owner、原 observation、源、receipt/Raw 与事实字段。fixture 的部分拒绝检查只在验证函数执行，不是已存在的正式产品统一写入 gate；其余实际 SQLite FK/PK 拒绝。断言结果由程序记录，未降低失败门槛。
- 该原型只测试同一 AC collector 管理 AP 的 synthetic optical/online/Radio/WLAN observations；不是对实际光衰采集方式、直接 AP endpoint、网络传输层字节或数据源能力的证明。

## 二、四库持久化角色与实际结果

| 库/层 | 实际合成记录 / 验证重点 |
|---|---|
| Static | 4 ordinary（AC、第二 AC、retired AC、SWITCH），3 FIT-AP，2 Radio/2 WLAN、3 typed source bindings；其中 retired owner AP 为故意保留的反例，应用 gate 禁止活动准入，不能把该孤儿式合成关系误认为真实合法事实。AC=1/AP=1 两表自主签发仍可分辨。Radio/WLAN 通过 AP FK 和 `(fit_ap_id,radio_id[,wlan_id])` 作用域明确父子。 |
| Tasks | 3 任务：AC 盘点（exec=DEVICE, subject=DEVICE AC）、合成 AP 光衰（exec=DEVICE AC, subject=FIT_AP AP，原观察来自另一个 AC inventory task/ordinal）、SYSLOG（SITE，目标空）。两套执行/原观察 source/generation 实际不同且核证。错站点、域、owner、revision、未知原观察、失效来源被拒绝。 |
| History/Raw | 3 receipt / 4 facts（已确认 AP inventory 一行、UNKNOWN 未决一行、已确认 AP optical 一行、站点 SYSLOG 一行）。receipt 与 Task 全 16 字段逐一对比、Raw 文件名+长+SHA verified；具体 AP Fact 有 AC owner/assignment rev，UNKNOWN AP id NULL + reason，SYSLOG entity_id NULL；相同 task+ordinal 重复被 PK 拒绝。 |
| Dynamic | 4 Current（OPTICAL, ONLINE, RADIO, WLAN）均关联 exact confirmed fact+receipt hash；错误类别/站点/Radio/WLAN 父关系/证据/operation/UNKNOWN 投影均拒绝。Observed IP 为可空 observation 属性；一个 ONLINE 例使用文档保留的 TEST-NET 占位符、其余三行 NULL。报告不含实际 IP 地址，不存在真实光衰数值。更改 observed_ip 后重复 INSERT 同 identity+kind+resource key 被 PK 拒绝，明确不是身份主键、未建立 AP 地址实体、历史 DHCP 或租约。 |
| 新进程冷读 | 关闭原全部连接/commit 后另启 Python 子进程以四个文件的 mode=ro 打开；四库 `PRAGMA integrity_check` 分别 ok，`foreign_key_check` 全无行；site_meta、每个任务/receipt/fact/current 重新核对，3 个合成 Raw 文件摘要一致，冷读前后 7 个 SQLite/Raw 文件 SHA 逐一相同。 |

## 三、实际断言逐项

| Test | Result |
|---|---|
| P01 independent SQLite PK both equal 1 | PASS positive |
| N01 wrong site | PASS rejected: wrong site |
| N02 unknown AP id | PASS rejected: missing row |
| N03 non-AC owner | PASS rejected: collector/owner not in-service AC |
| N04 retired AC owner | PASS rejected: collector/owner not in-service AC |
| N05 mismatched AP owner | PASS rejected: AP owner/revision inactive or wrong |
| N06 stale owner revision | PASS rejected: AP owner/revision inactive or wrong |
| N07 Static FK rejects missing AP parent | PASS rejected: FOREIGN KEY constraint failed |
| P02 AC inventory collector typed DEVICE | PASS positive |
| N08 AP-domain collector rejected despite same number | PASS rejected: AC target |
| P03 AC observation subject typed FIT_AP | PASS positive |
| P04 unresolved observation no fake AP | PASS positive |
| N09 wrong receipt collector type | PASS rejected: receipt tuple mismatch |
| N10 raw digest mismatch | PASS rejected: raw binding mismatch |
| N11 fact wrong AP owner | PASS rejected: AP owner/revision inactive or wrong |
| N12 fact wrong evidence hash | PASS rejected: fact receipt digest |
| N13 unresolved observation cannot insert inferred ID | PASS rejected: unknown must not invent identity |
| P05 AP optic task independent exec+obs source/gen | PASS positive |
| N14 opt subject wrong type same numeric ID | PASS rejected: collector vs subject |
| N15 opt observation not same source/gen | PASS rejected: observation source/owner |
| N16 opt observation is unknown ordinal | PASS rejected: observation member mismatch |
| N17 opt execution source binding stale | PASS rejected: typed binding missing/ambiguous |
| N18 opt wrong assignment revision | PASS rejected: AP owner/revision inactive or wrong |
| P06 optical fact exact AP identity and receipt | PASS positive |
| P07 legal site SYSLOG null target | PASS positive |
| N19 SYSLOG cannot piggyback same numeric entity | PASS rejected: Syslog scope |
| P08 SYSLOG fact null entity | PASS positive |
| P09 confirmed OPTICAL Current | PASS positive |
| P10 confirmed ONLINE Current | PASS positive |
| P11 confirmed RADIO Current | PASS positive |
| P12 confirmed WLAN Current | PASS positive |
| N20 current wrong domain | PASS rejected: current domain |
| N21 current wrong site | PASS rejected: wrong site |
| N22 current wrong radio membership | PASS rejected: missing row |
| N23 current wrong WLAN membership | PASS rejected: missing row |
| N24 unknown fact cannot become confirmed Current | PASS rejected: current must reference exact confirmed fact |
| N25 wrong Current evidence hash | PASS rejected: current receipt identity |
| N26 optical Current cannot use inventory fact | PASS rejected: wrong projection operation |
| N27 duplicate fact row rejected by PK | PASS rejected: UNIQUE constraint failed: facts.task_id, facts.ordinal |
| N28 malformed observed IP rejected | PASS rejected: 'INVALID' does not appear to be an IPv4 or IPv6 address |
| N29 changed observed IP cannot create second identity key | PASS rejected: UNIQUE constraint failed: current.site_id, current.domain, current.entity_id, current.kind, current.radio_id, current.wlan_id |
| P15 null vs populated observed IP accepted without new identity | PASS positive |
| P13 exact counts after negative probes | PASS 3 tasks / 3 receipts / 4 facts / 4 Current |
| P14 separate process read-only cold verify | PASS integrity/FK/type/receipt/fact/current; all fixture hashes unchanged |

## 四、裁决与 ROG 后续范围

本轮仅证明独立 PK 数字重叠在**明确三元 typed target、从属关系核验、同库 FK/PK、跨四库应用校验**下可以安全引用；裸 ID 比较不成立。不需要为了避免同号创建统一整数签发登记器。在正式新 Schema 中需要修改旧的共用 `device_id` 与 `ac_id != fit_ap_id` 判断，所有目标必须传入 site/domain/id，来源绑定也带域；管理主体 AC 与观测 AP 两个字段、历史关联证据固化。SYSLOG SITE 仍允许空 ID，不以 0/虚构设备填充。Current 严格来自 confirmed fact，原 evidence hash 和观察键必须绑定，UNKNOWN 不晋升。

这些是合成测试结果，不证明实际 AC 拿到的 IP、直接光衰接入能力、正式 writer fence、进程异常恢复、具体 Product API/Renderer 或四库多文件原子提交已实现。历史改派后读回与退役的产品语义要由 ROG 用真实原观察实现，fixture 仅核验当前 owner/revision 对活动任务的准入。未知真实 Radio/WLAN、历史拓扑/归属不补造，合成样本不提升 Golden 等级。下一步由 ROG 将已核证的新契约接入现有正式 Owner/Scheduler/Repository 和 Raw/Facts/Current/History、再在隔离新根运行 Product；未见实际 Windows 原生完整链、真实设备、重启恢复证据前 Product/G2 均 NOT VERIFIED。

所有脚本、SQLite 文件和合成 Raw 仅留下面的局地隔离目录，不上传 GitHub；本次提交只允许该脱敏报告。

## 五、证据文件及 SHA-256

本地隔离目录：`D:\NetConsoleData-vlab\evidence\dot-d22-20261231\fourstore-fixture\d22-fixture-1ee049174818`

| File | Bytes | SHA-256 |
|---|---:|---|
| dynamic.sqlite3 | 16384 | `bc589cdf3c459050cfdcb7e181805e50ea503dbf404cd642022e320eb03e53dd` |
| history.sqlite3 | 20480 | `bec7e1d3ab4fccbc578b951cf455d6885beb35e368cdbb44244ae6d413c99133` |
| results.json | 6010 | `41eef6928cab9dbdd06228a62b33e9c898d2d4221b1f7bfade763913de67efda` |
| static.sqlite3 | 45056 | `4319990d7501ba05b0816bff4d245d3964e02e63936768421b7df60c22b5055e` |
| tasks.sqlite3 | 16384 | `a8538d7fa0f53b6a4d96fc9072e563988a454e884943e1eb0b0cf6bab2826428` |
| TEST_ONLY_raw_101.bin | 63 | `dc050af85c6dfe2fa0e298b9be6e1ad08392fe044d9c5bebc4c687388a32a29e` |
| TEST_ONLY_raw_102.bin | 63 | `d62a65ddc477cb9c9500106c6803cf7afe3d705a202649656bd2f561d2db9a19` |
| TEST_ONLY_raw_103.bin | 63 | `5d78f747a37e62ff4b6a5edfa146074b07d9d3cfad1adb4fcca08e26e29e92cd` |
| validate_contract.py | 18552 | `1298c77b96b2d393e165fe4fc05e1ecb6a25dafddde756c8ac5f057291b2ba29` |
