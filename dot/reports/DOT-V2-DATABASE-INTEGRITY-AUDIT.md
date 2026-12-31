# DOT-V2-DATABASE-INTEGRITY-AUDIT

2026-12-31 UTC+08:00 | 独立审计；固定源码 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27。仅 VLAB 独立副本查询、仓库方法复现；不修改正式数据、生产源码或 nc-v2。

## 物理完整性 PASS
本机 D:\NetConsoleData-dev-v2 共 4 个局点目录（1、2、9001、999001）16 个库；同名本地 ZIP 包含 1、2 的四库共8个。ZIP SHA-256：ddf8f0aca7fe3699f202f975322751b099152540644101d0f5e802ac52c7e49e；大小 126199 bytes；CRC PASS；8/8 原始字节与对应当前文件相同。聊天上传附件的独立物化通道未能创建工作目录，未独立核证该附件与本机同名 ZIP 字节完全一致；本机 ZIP 已全部核证。
| 库 | bytes | 源SHA-256 | SQLite现代 integrity | FK违规 | STRICT表 | 索引 |
| --- | --- | --- | --- | --- | --- | --- |
| 1/static.sqlite3 | 225280 | 4e87a8aa2979cc97ff254664c7f1293ee3074e9925480ca3d1605cf91ec5f8e3 | ok | 0 | 16 | 5 |
| 1/dynamic.sqlite3 | 49152 | aedd6f515e250f66fc1af96ed39281672c15154ee4c7b4bfa75db24f19879410 | ok | 0 | 6 | 4 |
| 1/tasks.sqlite3 | 45056 | fde2b165a90851122f65e6bbd2e4ef464604a395896e875094c73031a18c111f | ok | 0 | 4 | 1 |
| 1/history.sqlite3 | 90112 | 1473c33d20bbf206ceac2d7f81905328c70f0e3ca1ce4c741eb33bf0d692025a | ok | 0 | 8 | 9 |
| 2/static.sqlite3 | 335872 | 831d21665e1f4dc89d9edbad4b261afc688ba1a6804747008f78259d70afef18 | ok | 0 | 16 | 5 |
| 2/dynamic.sqlite3 | 49152 | 02cd9b697683831f677fdc395f4d635e41648d8e56cd9088d02b937eb456fa35 | ok | 0 | 6 | 4 |
| 2/tasks.sqlite3 | 45056 | 196bea4e25aae055cbc0053941bfb83abd360323c15f2055f615892db2807c35 | ok | 0 | 4 | 1 |
| 2/history.sqlite3 | 90112 | da7a3b08eaaf7c02c1fb3950c37fe8528bf5f082ef773ae0685376ad86045704 | ok | 0 | 8 | 9 |
| 9001/static.sqlite3 | 102400 | ee6d10655b8c2334ae3c89e6f49b333824f21b9a68cd1d6e4975fc9154666ee2 | ok | 0 | 16 | 5 |
| 9001/dynamic.sqlite3 | 49152 | 38f1b535eb3654644574bfb6ec5f07683efc7e55ce8d63d2e789406527e2094e | ok | 0 | 6 | 4 |
| 9001/tasks.sqlite3 | 45056 | 1fce13f491fafb4b2d939fe615aec42046f8f71dd46e9c1b59ee6d909994cd9c | ok | 0 | 4 | 1 |
| 9001/history.sqlite3 | 90112 | 3fe136e263833d7efd983bf4e15c720160d97a8044eb56c7891f7f50fcf30173 | ok | 0 | 8 | 9 |
| 999001/static.sqlite3 | 102400 | 4be0801b66c8b344f1e383e6ecceefd452f5e0d3948630bb70b54445d7fd5a6a | ok | 0 | 16 | 5 |
| 999001/dynamic.sqlite3 | 49152 | 168d76bc0b09a9e637a8a2cb19d521e5c6bb393751fcba526393e66106373237 | ok | 0 | 6 | 4 |
| 999001/tasks.sqlite3 | 28672 | adc9ec6e61c971dfae37fc175f4b5a9c74ab3d92b4b4ea2183e539d5a0a440dc | ok | 0 | 4 | 1 |
| 999001/history.sqlite3 | 77824 | 7bffd24ff0510d378e4bd05cba85b0c1695509728934137d1fa85c9ad135381d | ok | 0 | 6 | 9 |
- 现代 SQLite 3.50.4 对本机16/16、ZIP8/8 integrity_check 与 quick_check = ok，外键检查均0；页头、页大小、物理页数一致；原始16库在检查完成后 SHA 全部不变。
- 原始 V2 目录无 WAL、SHM、rollback-journal；16库当前 journal_mode=delete，独立副本使用只读连接检查。复制前/后大小、mtime、SHA 与 sidecar 集合核对；未打开原始 SQLite 连接，不触发 checkpoint，不声明历史停机过程已经证明。
- V1 devices、另一个 NAS SQLite 连接只做独立副本完整性检查，均 PASS，不纳入 V2 四库结论。
- 物理完整性不是跨库业务完整性；9001 有独立关系缺口，见 Schema 审计。
