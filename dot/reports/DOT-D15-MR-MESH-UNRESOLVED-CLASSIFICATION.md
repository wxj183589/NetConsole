# DOT-D15-MR-MESH-UNRESOLVED-CLASSIFICATION

核验日期：2026-12-31（UTC+08:00）。只读取既有 VLAB 中 SHA 核证的隔离资产；不扫描 E:\1，不修改原始数据、V2 代码，不进行迁移。

## 分类结果
在线 141,743 条均 unresolved/exact_alias_not_found。逐条交叉比较当前 alias 与历史 Radio 观测：
| 来源 | 状态 | 原因 | peer 当前 | local 当前 | 历史 peer Radio | 行数 |
| --- | --- | --- | --- | --- | --- | --- |
| E09-archive | unresolved | exact_alias_not_found | NO_CURRENT_ALIAS | MULTIPLE_CURRENT_ALIASES | NO_HISTORIC_RADIO_OBSERVATION | 22 |
| E09-archive | unresolved | exact_alias_not_found | NO_CURRENT_ALIAS | NO_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 38 |
| E09-archive | unresolved | exact_alias_not_found | NO_CURRENT_ALIAS | ONE_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 32182 |
| E10-archive | unresolved | exact_alias_not_found | NO_CURRENT_ALIAS | ONE_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 109501 |
在线 snapshot 索引标记 not_checked：杭9 1,350、杭10 263。其含义不能仅凭标记猜测业务错误；既有链路级理由必须保留。
离线 1,166,337 条：
| 来源 | 状态 | 原因 | 当前别名基数 | 历史 Radio | 行数 |
| --- | --- | --- | --- | --- | --- |
| E09-archive | ambiguous | duplicate_exact_alias | MULTIPLE_CURRENT_ALIASES | NO_HISTORIC_RADIO_OBSERVATION | 1349 |
| E09-archive | matched | switch_station_missing | ONE_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 77918 |
| E09-archive | unresolved | exact_alias_not_found | NO_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 3015 |
| E10-archive | matched | station_topology_missing | ONE_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 69 |
| E10-archive | matched | switch_station_missing | ONE_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 839643 |
| E10-archive | unresolved | BLANK_OR_OTHER | ONE_CURRENT_ALIAS | NO_HISTORIC_RADIO_OBSERVATION | 244343 |
特别核证：杭10 **244,343** unresolved 均为实际空字符串（非 NULL、非其他枚举），当前唯一 alias 命中，但历史 Radio 观测缺失。不是可自动修正的错误。杭9 **1,349** ambiguous 的 duplicate_exact_alias 与当前多候选相符；必须保持多义。杭9 **3,015** unresolved 当前无候选。两线 **917,630** matched 仍有 switch_station_missing/station_topology_missing，不能称为站点或区间已匹配。
| 来源 | 状态 | 理由存在 | 行数 | site非空 | section非空 | radio非空 | 原始行号/偏移均存在 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| E09-archive | ambiguous | PRESENT | 1349 | 0 | 0 | 0 | 1349 |
| E09-archive | matched | PRESENT | 77918 | 0 | 0 | 77918 | 77918 |
| E09-archive | unresolved | PRESENT | 3015 | 0 | 0 | 0 | 3015 |
| E10-archive | matched | PRESENT | 839712 | 0 | 0 | 839712 | 839712 |
| E10-archive | unresolved | EMPTY | 244343 | 0 | 0 | 0 | 244343 |
历史 Radio MAC 观测组杭9 625、杭10 2654；对本批 peer 没有精确 MAC 历史 Radio 观测，不能据此说设备不存在。当前别名关联不代表历史有效期；禁止 local→peer 方向替换、以IP/名称回填、将 matched 等同已核证位置。
D15-EVIDENCE.json 含按类别的在线和离线记录引用、索引状态、原始行/偏移以及每个源 DB SHA；离线示例附 source_files 的源 SHA。未证实关系为 UNKNOWN。证据是 V1 记录与快照对照，不是 V2 Product 回放或代码缺陷证明。
