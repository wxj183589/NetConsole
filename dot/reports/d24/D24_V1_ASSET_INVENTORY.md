# D24 V1 Asset Inventory

## 盘点范围与证据边界

- 源根以 `<source-root>` 表示；仅读取目录项、文件元数据、文件头和可安全核验的 SQLite 结构聚合。
- 不跟踪 symlink/reparse point；不读取敏感命名文件的内容，不输出路径、账号、密钥、真实 IP/MAC/设备名或日志正文。
- `D24_HINT` / `D25_HINT` 是文件名线索，不是业务事实；未命中的资产保持 UNKNOWN。
- 资产编号 `asset-000001` 等与私有 manifest 一一对应，公开报告不暴露源文件名。

## 业务类别计数

| category | files |
|---|---:|
| AC | 20 |
| DEVICE | 63 |
| FACTS | 9 |
| FIT_AP | 18 |
| HISTORY | 8 |
| LLDP | 1479 |
| MESH_MR | 262 |
| MULTI:DEVICE+FIT_AP | 3 |
| MULTI:DEVICE+FIT_AP+OPTICAL | 6 |
| MULTI:FIT_AP+RAW | 8 |
| MULTI:MESH_MR+RAW | 1066 |
| MULTI:QUICK_PING+RAW | 8 |
| OPTICAL | 3321 |
| QUICK_PING | 54 |
| RAW | 54 |
| TASKS | 21 |
| UNKNOWN | 17058 |

## 存储位置线索（非业务分类）

| storage hint | files |
|---|---:|
| backups | 33 |
| config | 13 |
| migrations | 2 |
| none | 1 |
| runtime | 164 |
| sites | 23245 |

这些线索只用于后续区分 backups/runtime/staging 等可能重复或非业务资源；重复判断以 SHA-256 为依据，不能仅凭目录名结论。

## 文件载荷分类与顶层分组

| content class | files |
|---|---:|
| ORIGINAL_LOG | 252 |
| OTHER | 1312 |
| RAW | 19084 |
| SQLITE | 312 |
| STRUCTURED | 2498 |

| top-level group | files |
|---|---:|
| backups | 33 |
| config | 13 |
| migrations | 2 |
| runtime | 164 |
| runtime_mode.json | 1 |
| sites | 23245 |

`RAW` 和 `ORIGINAL_LOG` 仅由文件名/扩展名线索分类，未读取日志正文；分类结果不是业务语义证明。

## 脱敏局点聚合

| site group | files | bytes | mtime UTC range |
|---|---:|---:|---|
| site-0001 | 10,443 | 3,888,249,674 | 2026-07-24 to 2026-12-28 |
| site-0002 | 11,940 | 6,875,939,379 | 2026-07-27 to 2026-12-28 |
| site-0003 | 831 | 802,286,068 | 2026-09-01 to 2026-12-28 |
| site-0004 | 31 | 3,161,443 | 2026-10-24 to 2026-12-28 |

局点名称已替换为稳定的 `site-####` 标识；完整相对路径只在私有 manifest 中保留。全体文件 mtime（UTC 日期）范围：`2026-07-24` 至 `2026-12-28`。

## SQLite 结果

- 候选：310；immutable 只读结构核验：158。
- 有 WAL/SHM、元数据变化、打不开或其他不安全条件的候选均为 `UNVERIFIED`；本盘点没有 checkpoint、VACUUM、修复或迁移。
- SQLite 表计数、字段集合和脱敏日期聚合保存在私有 manifest；值正文未读取或输出。

## D24 / D25 映射

- D24 文件名线索数量：0。
- D25 文件名线索数量：0。
- 其余资产及冲突线索：UNKNOWN，留给 D25 映射批次按业务证据处理。
