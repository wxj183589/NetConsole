# D22-02｜FIT-AP 独立分表隔离数据适配报告

**状态：PASS（真实结构投影、隔离 Static 原型），PARTIAL（完整业务资料与真实采集数据），Product NOT VERIFIED。** 本轮不执行正式 schema、迁移或产品采集。

## 1. 固定输入及边界

实读 GitHub nc-v2 `4bde678191d2451ed9ec055d6448d7e710719b84`。该提交的 `src/netconsole/repositories/v2_integer_foundation.py:1375–1398` 仍为 devices 含 fit_ap 与 fit_ap_ac 关系；前次 B215/B216/B217 是候选文档，不是新 schema 实装。**本轮以用户最新的简化方案为验证目标（两张业务表独立整数主键、显式类型化引用），不再将此前单一 registry 或 CONTROL 发号体系作为实施要求。**

已核证的脱敏源清单：`d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json`；Git blob SHA-256 `77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba`。为了实际验证 **全量真实关系形状** 而不是按汇总虚构行数，使用 D17 既有本地隔离 Static 副本（D:\NetConsoleData-vlab\evidence\dot-db-audit-20261231-1752\copies\live\1 和 2），不是原始数据根，不重新扫描现场资产。先与 D17 SHA 核实后仅 `mode=ro&immutable=1`，`PRAGMA query_only=ON` 读取最小必要结构投影：device_id、kind、retired；fit_ap_id、ac_id；另只计数 name 缺失数，不读名称文本、地址值、凭据、MAC、Raw、日志或源配置。原始业务 ID 不输出，建立每站两套顺序匿名试验 ID。不是生产 ID 迁移，不能拿这些 ID 写正式库。

核验输入前、后 SHA-256 完全相同，隔离旧副本无 WAL/SHM/journal。两个独立新 SQLite 原型文件仅在 VLAB 新目录创建，未触碰正式数据与代码。Python 3.13 内置 SQLite 3.50.4；打开 FK 检查。旧数据库及新试验数据库、脚本均只保存在 ROG 本机，Git 仅提交聚合报告。

## 2. 目标结构（仅验证原型，不是正式 DDL）

- 普通 `devices(device_id INTEGER PRIMARY KEY AUTOINCREMENT, kind CHECK switch/ac/mr/other, label, retired, UNIQUE(device_id,kind))`，禁止插入 fit_ap。
- 独立 `fit_ap_devices(fit_ap_id INTEGER PRIMARY KEY AUTOINCREMENT, ac_id, ac_kind CHECK ac, label, retired, FOREIGN KEY(ac_id,ac_kind) REFERENCES devices(device_id,kind) ON DELETE RESTRICT)`。两个表各有正整数序列；同一站两表数字重复是**合法**的，不是同一实体。
- `fit_ap_radios(radio_id,fit_ap_id FK,radio_index)`、`fit_ap_wlans(wlan_id,radio_id FK,wlan_key)` 子父链，真实输入未提供权威静态 Radio/WLAN 键，表留空而不是造行。
- 仅通用目标需要 `(site_id,entity_kind,entity_id)`；如果某个字段本身明确是 `fit_ap_id` 或 `ac_id` 且入口限定实体域和局点，则该字段可正常是整数。跨域通用入口 MUST 同时验证业务 expected kind。即使同一数字在两个表均存在，也不能靠先查哪个表、按 IP/MAC/名称推断、或操作默认类型来修正输入。
- 退役保护：AC 退役时拒绝有效 AP，FK 阻止硬删除仍有关联的 AC；活跃 AP 需在役 AC。AP 缺失或当前未观察不能自动退役；不开发复杂发号、跨根同步或历史迁移机制。AP IP 仅 AC 实际观测属性，可为空，不作为 identity。

## 3. 实际运行结果

| 指标 | 杭9 | 杭10 | 合计 |
|---|---:|---:|---:|
| 普通设备写入 | 117/117 | 76/76 | 193/193 |
| FIT-AP 写入 | 683/683 | 950/950 | 1633/1633 |
| AC（普通中） | 3 | 3 | 6 |
| AC→AP 关联按原行边 exact | 683/683 | 950/950 | 1633/1633 |
| AC 子数分布（含零） | 0/189/494 | 0/0/950 | 独立局点，勿合并 |
| 缺失归属 | 0 | 0 | 0 |
| 源非空档案名称检查缺失 | 0 | 0 | 0 |
| 源普通/ AP 退役行 | 0/0 | 0/0 | 0/0 |
| 两表相同数字 ID | 117 | 76 | 193 对 |
| 相同数字 typed lookup 分别命中正确实体 | 117/117 | 76/76 | 193/193 |
| type/site 负例拒绝 | 3/3 | 3/3 | 6/6 |
| SQLite FK/退役负例拒绝 | 5/5 | 5/5 | 10/10 |
| integrity_check | ok | ok | 2/2 |
| foreign_key_check | 0 | 0 | 0 |
| 关闭后独立新连接回读全部 AC/AP 边 | 683/683 | 950/950 | 1633/1633 |
| 真实 Radio/WLAN | 0/0（无输入） | 0/0（无输入） | NOT VERIFIED |

负例全部实际执行：普通表插入 fit_ap；非 AC 普通设备作为 AP 父；不存在 AC；删除含 AP 的 AC；退役含在役 AP 的 AC。每项 SAVEPOINT 回滚，前后普通/AP 计数保持一致。typed lookup 分别拒绝：无类型裸 ID、与业务 expected kind 不符、跨 site 同号。新原型结构声明的 FK、trigger、查询实现不是用户的正式库或 Product 代码。**193 对真实结构匿名 ID 的重号是有意设计的反证，表明显式域及作用域保证可区分，而不是证明现有正式 API 已通过隔离。**

## 4. 真实证据不足，不能直接填表

- 1633 AP 无已核证 AP 普通管理地址、source binding、组织/区段（D17）。最新 IP 需以后 `dis wlan ap all` 核证采集返回；当前隔离 Static 不伪造 IP，不因没有 IP 阻止身份/AC 关系。
- 两个局点的旧 Dynamic/Tasks/History 无本轮可复现的 AP 真实业务事实；不能把旧表中不存在的光衰值、Radio/WLAN Current 或历史事件虚构为真实。四库隔离合成验证单独见 D22_FOUR_STORE_VALIDATION.md；真实光衰/Radio/WLAN/Cold Product 仍 NOT VERIFIED。
- 9001 原有缺父 AP 单独 UNKNOWN，无局点 profile，不纳入两个已核证站点，不丢弃其历史或推定 AC。从前核证的站点级 SYSLOG 5 项空目标是合法契约，不作孤儿记录。
- 同 AC 名称重复组 0（D17）仅是名称检查，MAC/SN/物理重复并未在本轮审计；名称/IP/MAC/SN 都不是全局身份。未核证重复状态为 UNKNOWN，而不是“绝无重复”。

## 5. 证据指纹与重现

| 私有本地证据（不上传） | SHA-256 |
|---|---|
| 旧隔离杭9 static.sqlite3（输入前后相同） | 4e87a8aa2979cc97ff254664c7f1293ee3074e9925480ca3d1605cf91ec5f8e3 |
| 旧隔离杭10 static.sqlite3（输入前后相同） | 831d21665e1f4dc89d9edbad4b261afc688ba1a6804747008f78259d70afef18 |
| D22-static-adaptation.local.py | 775971e8b58383bb95b20b2e7e2e951a01dc2886702c96099643903b8d2cd459 |
| D22-static-adaptation-results.local.json | ba3ce5cac78bbd300d2f8ea69aae58b5c70b5146291299a1c884f11ccdb90e46 |
| static-adaptation-private/site-1-static.sqlite3（69632 B） | a7fa3296e93e3ef772b4ebe7d1e998297dc7901b67fbb2b2620447e6233109b2 |
| static-adaptation-private/site-2-static.sqlite3（77824 B） | 7988ebfb421539abfa1202042d96b99cc799267f417b1efe2ff728030b92ed26 |

重现方法（授权使用之前的隔离副本）：核验 source Static hash；只读最小投影；按原表逻辑 ID 顺序分出普通/AP、每个域独立从 1 生成匿名试验 ID；以映射表达真实 AC→AP 边；开启 FK，以独立 SQLite 文件批量写入；对 1633 条边逐条比较集合；对 193 对重号按显式类型查询；执行 16 项负例（6+10）；完整性/外键；关闭后新的只读连接逐条对账；再次核验源哈希。脚本首次创建目录时防止覆盖，已存在拒绝执行，不建议清理旧证据重跑。

结论：**真实分类与 AC 归属容纳能力 PASS**。证明可用简单的物理分表和显式局点/实体类型隔离，允许两表数字重复。不能代表真实 Raw/Facts、光衰、Radio/WLAN、完整业务档案或正式 Product 已验收。正式 schema/代码仍由 ROG 决策和实现。
