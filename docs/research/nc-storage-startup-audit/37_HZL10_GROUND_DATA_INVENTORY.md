# HZL10 地面无人值守真实备份数据清单

## 审计范围

- 数据根：`D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10\files\rail_transit\ground_unattended`
- 审计时间：2026-12-12（Asia/Shanghai）
- 访问方式：PowerShell、Python 流式读取、SQLite `mode=ro&immutable=1`
- 源目录操作：只读；未创建索引、缓存或临时文件；未解压、未写入、未执行迁移

## 文件级清单

| 类型 | 文件数 | 字节数 | 说明 |
| --- | ---: | ---: | --- |
| `.ndjson` | 4,688 | 11,012,433,647 | Heartbeat Fleet Ping、Syslog，以及少量空 spool 文件 |
| `.jsonl` | 180 | 5,281,957,968 | Heartbeat Timeline、AC snapshots、Fleet Ping layout |
| `.json` | 2,258 | 8,833,591 | Syslog 配置审计证据 |
| `.gz` | 4,018 | 235,207,995 | 4,018 个 Fleet Ping 压缩副本 |
| `.sqlite` | 1 | 6,380,621,824 | `index.sqlite` |
| `.sqlite-shm` | 1 | 32,768 | SQLite 共享内存文件 |
| `.sqlite-wal` | 1 | 0 | 当前无 WAL 内容 |
| `.zip` | 2 | 535,179,621 | `index.zip` 和 2026-11-21 业务归档 |
| **合计** | **11,149** | **23,454,267,414** | 不含 ZIP 解压后重复计数 |

没有发现 Reparse Point、Junction 或 Symbolic Link。

## 目录与数据类别

| 位置 | 实际内容 | 全量流式记录数/成员数 |
| --- | --- | ---: |
| `heartbeat/fleet_ping` | Heartbeat/普通 Ping 原始样本；`.ndjson` 与 `.gz` 成对 | 11,279,774 条样本；另有 1 个 `layout.jsonl` 元数据行 |
| `heartbeat/timeline` | Ping 与 AC/MESH 关联时间线 | 11,485,833 条 |
| `active/*/realtime/syslog` | Syslog 原始流及 parser spool | 592,276 行 |
| `active/*/ac_snapshots` | AC/MR/AP 快照 | 282,361 条；2026-11-21 另在 ZIP 归档中 |
| `active/*/evidence` | Syslog 配置审计 JSON 证据 | 2,258 个 JSON |
| `archives/2026-11-21_*.zip` | AC snapshots、evidence、summary、scheduler 等 | 669 个 ZIP 成员；解压声明大小 54,655,661 字节 |
| `index.zip` | 仅含 `index.sqlite` | 1 个成员；解压声明大小 6,379,675,648 字节 |

未发现 `quick_ping` 目录、MR 独立采样目录、独立 AP/AC 数据库或 MESH 原始目录。MESH 事件实际存在于 Syslog 解析结果和 SQLite 表中，不是独立 Raw 目录。

## 时间覆盖

| 类别 | 时间字段 | 最早 | 最晚 | 备注 |
| --- | --- | --- | --- | --- |
| Heartbeat | `ts` | 2026-11-20 17:08:10.806 +08:00 | 2026-11-27 17:10:19.432 +08:00 | 采样时间，带毫秒偏移 |
| Timeline correlation | `ts` | 2026-11-20 17:08:17.948 +08:00 | 2026-11-27 17:10:19.432 +08:00 | `correlation_update` 另外使用 `transition_at` |
| Syslog | `receive_time` 或嵌套 `envelope.receive_time` | 2026-11-20 17:15:00.732 +08:00 | 2026-11-22 23:01:32.552 +08:00 | `device_time` 原始字段为空；设备时间嵌在 `raw_text` |
| AC snapshots | `received_at` / `device_time` | 2026-11-20 17:14:32 | 2026-11-25 15:24:24 | 字符串无时区，不能直接当 UTC |
| Evidence | `checked_at` | 2026-11-20 17:14:42.615 +08:00 | 2026-11-25 15:07:47.001 +08:00 | `verified_at` 有 136 条缺失或无效值 |

SQLite `ground_unattended_runs` 覆盖 2026-11-20 至 2026-11-25 六个运行日；恢复文件的最大时间可晚于运行日表的结束时间，不能仅使用 `run_date` 推断原始样本覆盖。

## SQLite 摘要

- `index.sqlite` 只读打开成功；连接设置 `PRAGMA query_only=ON`。
- `journal_mode=delete`，`-wal` 为 0 字节，`-shm` 为 32,768 字节。
- `page_size=4096`，`page_count=1,557,769`，`schema_version=107`，`user_version=0`，`freelist_count=0`。
- 146 个 SQLite 对象（表、索引、约束索引等）。
- 主要表记录数：`ping_summaries=563,701`、`ac_snapshots=358,870`、`events=616,533`、`wmesh_events=297,397`、`raw_files=4,684`、`train_endpoints=42`、`train_inventory=21`。
- Quick Ping 相关表均为 0 行。
- `raw_files` 注册 4,684 个相对路径；4,684 个主路径存在，4,018 个 gzip 路径存在，0 个路径越界或缺失。

未执行 `VACUUM`、checkpoint、迁移、修复或任何写 SQL。查询计划检查只使用 `EXPLAIN QUERY PLAN`。

## 初步结论

1. HZL10 具备可用于真实 Ground 回放的 Heartbeat/Ping、Timeline、Syslog、MESH 事件、AC 快照和 Raw 证据。
2. 真实数据不是完整 Quick Ping 数据集：Quick Ping 在文件和 SQLite 中均不存在，不能生成或伪装为可用指标。
3. 2026-11-21 AC 数据主要位于归档 ZIP；回放读取器必须支持 active 文件与归档成员并明确来源。
4. SQLite 与当前 Raw 文件不是简单一一对应：AC 表包含归档日数据，Raw 注册表还存在恢复态记录。回放必须保留 `source_mode=archive-read-only`、缺口和来源状态。

## 安全证据

```text
SOURCE_MODIFIED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_WRITTEN=0
REAL_DEVICE_ACCESSED=false
PRODUCT_CODE_MODIFIED=0
COMMIT=NOT CREATED
PUSH=NOT RUN
```
