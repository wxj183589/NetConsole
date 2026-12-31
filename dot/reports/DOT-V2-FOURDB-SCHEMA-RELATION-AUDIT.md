# DOT-V2-FOURDB-SCHEMA-RELATION-AUDIT

2026-12-31 UTC+08:00 | 独立审计；固定源码 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27。仅 VLAB 独立副本查询、仓库方法复现；不修改正式数据、生产源码或 nc-v2。

## 结构与版本
各域 site_meta 均需要 site_id/域/version 精确为3；实测16/16符合源码 _SCHEMA_VERSION=3。PRAGMA user_version=0、application_id=0 属独立机制，不能据此判定 schema 0 或损坏。schema_version 是 SQLite schema cookie，并非产品版本。源码 v2_integer_foundation.py:1944–1963 实际打开时设置 foreign_keys=ON 并验证 site_meta；本独立只读审计的默认 foreign_keys=0 并不证明产品未启用外键；显式 foreign_key_check 均0。
| 库 | site_meta | schema cookie | 表数 | 索引数 | 记录数(不含site_meta) | schema SHA-256 |
| --- | --- | --- | --- | --- | --- | --- |
| 1/static.sqlite3 | [1, 'static', 3] | 17 | 16 | 5 | 2798 | 76ddf78d5671ec77b92ec35815db8882bf2ba131ed196c60eb2b723e5f0a8cb5 |
| 1/dynamic.sqlite3 | [1, 'dynamic', 3] | 6 | 6 | 4 | 0 | 1ec23ec61abc9474c7f14f742c730d57945a8ed528318468474aa3560bc8b8e1 |
| 1/tasks.sqlite3 | [1, 'tasks', 3] | 19 | 4 | 1 | 0 | 821230fed978020014b56de11c53120f780a1139a0a0eaa9da37fcf31316776b |
| 1/history.sqlite3 | [1, 'history', 3] | 26 | 8 | 9 | 0 | 83ee00a7059fb63f3a9913d255882e401ae558539649ec4535329b32b276cd3c |
| 2/static.sqlite3 | [2, 'static', 3] | 17 | 16 | 5 | 5354 | 76ddf78d5671ec77b92ec35815db8882bf2ba131ed196c60eb2b723e5f0a8cb5 |
| 2/dynamic.sqlite3 | [2, 'dynamic', 3] | 6 | 6 | 4 | 0 | 1ec23ec61abc9474c7f14f742c730d57945a8ed528318468474aa3560bc8b8e1 |
| 2/tasks.sqlite3 | [2, 'tasks', 3] | 19 | 4 | 1 | 0 | 821230fed978020014b56de11c53120f780a1139a0a0eaa9da37fcf31316776b |
| 2/history.sqlite3 | [2, 'history', 3] | 26 | 8 | 9 | 0 | 83ee00a7059fb63f3a9913d255882e401ae558539649ec4535329b32b276cd3c |
| 9001/static.sqlite3 | [9001, 'static', 3] | 17 | 16 | 5 | 5 | 76ddf78d5671ec77b92ec35815db8882bf2ba131ed196c60eb2b723e5f0a8cb5 |
| 9001/dynamic.sqlite3 | [9001, 'dynamic', 3] | 6 | 6 | 4 | 0 | 1ec23ec61abc9474c7f14f742c730d57945a8ed528318468474aa3560bc8b8e1 |
| 9001/tasks.sqlite3 | [9001, 'tasks', 3] | 16 | 4 | 1 | 6 | 821230fed978020014b56de11c53120f780a1139a0a0eaa9da37fcf31316776b |
| 9001/history.sqlite3 | [9001, 'history', 3] | 22 | 8 | 9 | 2 | 83ee00a7059fb63f3a9913d255882e401ae558539649ec4535329b32b276cd3c |
| 999001/static.sqlite3 | [999001, 'static', 3] | 17 | 16 | 5 | 5 | 76ddf78d5671ec77b92ec35815db8882bf2ba131ed196c60eb2b723e5f0a8cb5 |
| 999001/dynamic.sqlite3 | [999001, 'dynamic', 3] | 6 | 6 | 4 | 1 | 1ec23ec61abc9474c7f14f742c730d57945a8ed528318468474aa3560bc8b8e1 |
| 999001/tasks.sqlite3 | [999001, 'tasks', 3] | 4 | 4 | 1 | 3 | 24fa817b753d1f782b2bcbdf1d42548f6d8ceaba6e4b959b7adf566a25f722cc |
| 999001/history.sqlite3 | [999001, 'history', 3] | 8 | 6 | 9 | 2 | ccadbc766e89bdae89cb85fb4d2854bffe92fdbe0de69dd520a025e41a760c1d |
## 跨库关系：PARTIAL
| 局点 | History缺任务 | History会话/来源不匹配 | History缺设备 | History地址不匹配 | 入场缺任务/会话 |
| --- | --- | --- | --- | --- | --- |
| 1 | 0 | 0 | 0 | 0 | 0/0 |
| 2 | 0 | 0 | 0 | 0 | 0/0 |
| 9001 | 0 | 1 | 1 | 1 | 0/0 |
| 999001 | 0 | 0 | 0 | 0 | 0/0 |
1、2 的 Dynamic/Tasks/History 除 site_meta 外均无业务记录，关联检查0违规但不是有负载时真实闭环验收。999001 1条交换机历史连接一致。9001 的 SYSLOG RAW_ONLY 历史1条存在静态设备、地址和会话来源关联缺口；同任务/会话 admission 存在、入场字段相同。不能把它误归为页损坏，也不得补写推测 ID。9001 并非 ZIP 内局点、无 site_profile，是否旧测试或故障恢复数据 UNKNOWN；ROG 应先核证该局点来源与 Raw 收据，再决定隔离或修复。999001 同样非ZIP、无 site_profile，不能当作正式局点业务证据。
现有四库是12月21–22日早期快照，缺少后来可选扩展表，999001 历史表数量不同。重点在副本验证最新 Product 的 schema admission/扩展及原数据冷读，不把不同旧快照表数当损坏。Raw 收据文件内容、完整长期恢复及真实运行未开展，NOT VERIFIED。
