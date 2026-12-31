# DOT-V2-NAVICAT-ROOT-CAUSE

2026-12-31 UTC+08:00 | 独立审计；固定源码 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27。仅 VLAB 独立副本查询、仓库方法复现；不修改正式数据、生产源码或 nc-v2。

## PASS：错误码11根因已实际复现，不是已证实的物理损坏
注册表只读取指定七个 SQLite 连接的 DatabaseFileName、SQLiteEncrypted、版本字段。全部存在，均 SQLiteEncrypted=0。Navicat Premium 16.3.7 安装目录自带 sqlite3.dll；直接调用导出 sqlite3_libversion 实测 **3.35.5**，不启动GUI，不连接原库。DLL SHA-256：14543abb93f48319ad178345612db7886f1908b2f7a25b08c2fddd51ee34e949。
| 连接 | 实际来源 | 该安装引擎读取独立副本 |
| --- | --- | --- |
| devices | V1 sites/hzl10/db/devices.db | PASS |
| dynamic | V2 1/dynamic.sqlite3 | rc 11 |
| dynamic_1 | V2 9001/dynamic.sqlite3 | rc 11 |
| static | V2 1/static.sqlite3 | rc 11 |
| static_1 | V2 2/static.sqlite3 | rc 11 |
| tasks | V2 1/tasks.sqlite3 | rc 11 |
| wg-easy | NAS SQLite（连接别名；具体 UNC 路径仅本机留档） | PASS |
16/16 V2 四库从已安装 DLL 使用 SQLITE_OPEN_READONLY，open_rc=0，随后 SELECT count(*) FROM sqlite_master 和 PRAGMA integrity_check 均返回 **11**，详细错误：malformed database schema (site_meta) - near "STRICT": syntax error。V1 devices 与 wg-easy 在相同 DLL 下均 integrity_check=ok。以上将报错确切缩小为五个已保存的 V2 连接以及同结构四库，不把另两个连接误归因 V2。原报告未提供当次点击的连接名，不能判断历史弹窗具体是五者中的哪一个。
SQLite 官方 [STRICT 文档](https://sqlite.org/stricttables.html) 说明 STRICT 自 3.37.0 才支持。现代引擎 3.50.4 对相同字节全部 PASS。结论：版本/Schema 语法不兼容（确认），不是文件页损坏、路径错或 ZIP 截断。路径确有 V1/NAS 和不同 V2 局点混杂，须辨认用途，但不是此复现错误的原因。不要执行 writable_schema、删 STRICT、VACUUM、重建、迁移或覆盖库；使用支持 SQLite ≥3.37 的管理工具/版本，并用现代引擎实际验证，未来 ROG 可在产品健康检查中提示最小版本。
