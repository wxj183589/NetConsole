# DOT-D18-MR-MESH-DATA-QUALITY-AUDIT｜独立真实数据核证

- 固定源码基线：`4e326890e7ac56a7f28178f9f6d227afa01e189b`，由 Dot 本轮远端回读；本轮是 V1 历史数据证据审计，而非 V2 Product 运行。
- 数据来源：D01/D02 已提取至 VLAB 的两个局点 V1 索引、设备库及离线解析库；沿用 D15 授权范围，不重新扫描 E:\1，不访问或修改生产数据根。本轮逐库重新 SHA-256 核对 D02 既有清单，读前/后核对 DB/WAL/SHM；7 个非空 WAL 的离线数据库先独立复制到私有 D18 目录再以 SQLite mode=ro/query_only 打开。其余以 immutable=1/query_only 读取。
- 按实际 SQL 关联合并 24 库全部 1,166,337 条离线行和 141,743 条在线行；不是重复汇报 D15 总数，而是对 alias 证据类型、候选冲突、来源映射状态、revision、样本/会话键、同名设备及原始字节位置开展增量核证。
- **结论：身份、历史拓扑关联 PARTIAL；源行关系/代表性 Raw 证据 PASS；V2 四库真实 Product 验收 NOT VERIFIED / WAIT ROG。**

## 1. 离线身份缺口的新归因

| 局点/存量状态 | 行数 | 当前候选（本轮新核证） | 数据质量边界 |
|---|---:|---|---|
| 杭10 unresolved / 空原因 | 244,343 | 每条恰一个候选，但全为 H3C 派生 MAC alias；源文件 mapping_status=unknown；无实际 Radio 观测 | 缺失的是映射完成状态与可解释原因；不是当前无候选，也无法证实真实历史归属 |
| 杭9 ambiguous / duplicate_exact_alias | 1,349 | 全部候选多义、仅 derived alias；候选有效物理 MAC 和 SN 均冲突；无唯一最高数值匹配优先级、无唯一实测 Radio 候选 | 冲突明确，不可凭现有字段静默消解 |
| 杭9 unresolved / exact_alias_not_found | 3,015 | 无当前候选；无历史 Radio 观测 | 缺候选，不等于设备物理不存在 |
| 杭9 matched / switch_station_missing | 77,918 | 唯一 derived 候选；存储 AP MAC 与当前候选一致 | 现有记录的身份候选可复核，Radio 实测、历史位置仍 UNKNOWN |
| 杭10 matched / switch_station_missing | 839,643 | 同上；577,697 源映射 ready、261,946 unknown | 不以 ready 或 matched 替代历史实测 |
| 杭10 matched / station_topology_missing | 69 | 同上；25 ready、44 unknown | 站点/区间不可填补 |

合计 **917,630 条 matched** 的存储 AP MAC 与当前唯一候选一致，AP 名称也一致；但候选全部来自派生 alias，不是实际采集的 Radio/BSSID，且存储和候选均无站点、区间。全部离线 peer MAC 未在当前实际 Radio evidence 或历史 Radio key / exact sample-time 找到观测。不能用字面名称或当前 AP 身份推定事件时的实际位置；无需为提升 matched 比例修改历史数据。

杭9 ambiguous 的代表性真实行显示同一派生键同时落在两个实体（h3c_r1_derived / h3c_r2_derived），两个有效物理 MAC、两个序列号、同一个 AC、两个最高数值优先级候选；两者均无 observed-radio alias。原始 peer MAC 字节已核证，故是候选冲突，而不是原始 peer token 缺失。该情形保持 AMBIGUOUS。同理杭10空原因代表行的原始 peer MAC 可读，但当前唯一 derived alias 不是历史身份凭据；状态保持 UNRESOLVED，V2 新记录应提供结构化 reason（而非为迁就旧空字段强行补造事实）。

## 2. 在线 peer/local、会话及别名边界

| 诊断 | 杭9 | 杭10 |
|---|---:|---:|
| 在线行 | 32,242 | 109,501 |
| peer 无当前候选而 local 有候选 | 32,204 | 109,501 |
| peer/local 有效 MAC 完全相同 | 0 | 0 |
| peer/local 候选集合交集非空 | 0 | 0 |
| snapshot 或 session 缺失 | 0 | 0 |
| snapshot-session、AC 时间或 link-snapshot revision 不一致 | 0 | 0 |
| 历史 link revision 等于当前索引 revision | 0 | 0 |
| peer MAC 在多个会话出现（不同 MAC 键计数） | 79 | 53 |
| peer 名称对应多个 MAC 组 | 1 | 1 |
| peer MAC 对应多个名称组 | 0 | 37 |

实际数据表明 local 字段可以具有 AP 候选，peer 字段却没有，从 local 向 peer 复制实体会产生实质误归属。在线源字段的会话关联可核证，但没有给出 peer 事件时间的历史 Radio/拓扑证据。不能把列车 MR local MAC（或设备名）替换为 peer AP MAC。保留采集的原始两端标识及各自关联状态，不强行互换。在线场景没有原始行偏移字段：本轮只给出源 DB 哈希、行哈希、snapshot/session opaque ref，不把数据库记录哈希写成 Raw 报文 SHA。

## 3. 跨文件/会话、时间及命名

| 离线 peer 键组计数 | 杭9 | 杭10 |
|---|---:|---:|
| 不同 peer MAC | 345 | 1,439 |
| 出现在多个文件 | 13 | 848 |
| 出现在多个会话 | 213 | 1,014 |
| 出现多个存储身份状态 | 0 | 305 |
| 一个 peer 名称对应多个 MAC | 154 | 423 |

杭10 的 305 个状态差异键不能通过统一当前 alias 重新写回旧历史；不能据此认定同一实体在同一时刻冲突。跨文件/会话组合键分别包含源解析数据库 SHA、文件/会话标识，不能用裸局部整数 ID 或名称跨库合并。

本轮对每条离线 mesh_links 左连接 samples、source_files、mesh_sessions；全部 1,166,337 行：
- 缺 source/sample/session 行或 session key：0；
- sample 对 source/radio/时间不一致：0；
- session 对 radio/peer MAC/establish_time 不一致：0；
- peer 原始规范化 MAC 有效时与存储规范化 MAC 不一致：0；
- 离线身份映射使用的源 revision 等于此次设备库当前 revision：0；
- peer 当前/历史实际 Radio 观测：0。

这些是行内及存储引用一致性，不等同于原始数据所有字节已核证、时间连续性、真实 AC/AP 归属或 V2 Product 成功。本轮未重新执行 D13 时间顺序/设备时钟推断，也不重新定义时间语义：采集/设备/会话时间保留相互独立。

## 4. 代表性、可追溯样本

`D18-RELATION-SAMPLES.json` 含 10 份 G1 候选关系元数据（仅语义属性，不包含原始报文）。
- 5 个离线样本对照已有真实原始文件 SHA 唯一定位，payload 所属解压后字节区间已严格取出计算 SHA，offset 推导行号与源记录一致，切片含原始规范化 peer token，原始字节及文件哈希前后一致。
- 1 个杭10 matched/station_topology_missing 仅具源 DB 行、元数据记录和 offset，既有隔离 Raw 文件未找到 SHA 对应项，**原始字节 NOT VERIFIED**。
- 4 个在线样本仅数据库行 SHA 及外键引用验证，**无 Raw locator，不声称握有实际 Raw**。
- 5 个真实 byte slice：D18-OFFLINE-09-01/02/03、D18-OFFLINE-10-01/03；分别为 matched、unresolved、ambiguous、matched、空原因 unresolved。其余样本 D18-OFFLINE-10-02、D18-ONLINE-09-01/02/03、D18-ONLINE-10-01。
- 每个记录保留 sha256 源 DB、规范 JSON 行哈希、opaque source row/session/file ref、实际 source file manifest sha；可读 Raw 使用 source file SHA、logical decompressed SHA、byte slice SHA、line 和 offset 起止。规范行 SHA 覆盖 SQL join 投影，不是 SQLite 物理页 SHA。Raw 原文、真实身份、拓扑名和完整日志未进入交付。

D19 可采用这些经过核证的候选 cardinality、历史 UNKNOWN、peer/local 不可替换、存储关系状态作为 G1 Expected；只有实际 V2 Product 持久化及冷读可申请 G2。原始文件仍在 ROG 独立既有 VLAB，未上传。

## 5. V2 Facts 语义建议（供 ROG 审查，未修改正式契约）

1. Raw receipt 保持原始 source/byte SHA、行/offset（若来源具备）以及不可修改 payload。Parser Facts 保留实际 peer/local/radio/sample_time/establish_time；不因映射失败丢弃解析成功行。
2. 独立分离 parse/data_quality 与 identity 状态（UNRESOLVED / AMBIGUOUS / MATCHED_CANDIDATE），独立 topology 状态；匹配候选不自动表示“真实历史 AP/Radio 信息已核证”。
3. reason 需指向可观察事实：NO_CANDIDATE、MULTIPLE_EXACT_ALIAS、SOURCE_MAPPING_UNKNOWN、DERIVED_ONLY_WITHOUT_EVENT_TIME_EVIDENCE、TOPOLOGY_MISSING、INVALID_INPUT 等；旧空原因保留为 LEGACY_REASON_MISSING（建议枚举，并非此次决定公共契约）。唯一候选不等同于时间有效。
4. 匹配证据包含 identity index revision、alias evidence/source type、候选实体范围、语义时间和方法；同一源文件内 sample/session join 可以确定，跨文件范围须有稳定身份及时间证据。事件时间未知仍 UNKNOWN。
5. FIT-AP 独立实体整数 ID 和 AC 从属关系由 D17/ROG 设计；peer/local 引用按 role 明确区分，不能用 IP、名称或 current 最新归属覆盖历史事实。
6. Product 验收必须具备实际 Raw/Facts/History 四库链、停止、资源释放、重启冷读、Raw SHA 不变及本轮正反例对账；只读数据质量核证并不是 Product PASS。

## 6. 可复现与证据

- 机器可读总计与各类详细核验：`D18-MR-MESH-EVIDENCE.json`，样本：`D18-RELATION-SAMPLES.json`。
- 本地复现脚本 D18-audit.py，基于 ROG 已有 VLAB 的 D01/D02 清单，仅首次待授权证据路径；脚本 SHA-256 在校验回执记录。复现读取 `ap_identity_mac_aliases WHERE is_active=1`、实际 Radio evidence、historical radio BBSSID 及 entity；分组用实体 ID，保留 alias_type，不因 is_exact=1 即假定现场实际观测。原始 byte proof 采用 file.sha256/raw_sha256/content_sha256/archive_sha256/bundle_member_sha256 匹配本地 raw container 或 decompressed SHA 的唯一对照。
- SQL（同一 V1 隔离库，先核验 SHA；只读执行；以下字段可审阅证据来源）：

```sql
SELECT l.peer_identity_status, l.peer_identity_reason,
       f.identity_mapping_status, f.identity_index_revision, COUNT(*)
FROM mesh_links l LEFT JOIN source_files f ON f.id=l.source_file_id
GROUP BY 1,2,3,4;
SELECT l.id, l.source_line_number, l.raw_offset_start, l.raw_offset_end,
       l.peer_mac_normalized, l.radio, l.sample_time,
       s.source_file_id, s.radio, s.sample_time, m.peer_mac_normalized,
       m.radio, m.establish_time
FROM mesh_links l
LEFT JOIN samples s ON s.id=l.sample_id
LEFT JOIN mesh_sessions m ON m.session_id=l.session_id;
```
- 完整数据库和 Raw 未上传，不修改任何正式源码、Schema、DB，不执行 D20。所有上述候选保留 UNKNOWN/未核证边界，由 ROG 决定业务契约及最终 Product 验收。