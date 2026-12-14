# 01 存储盘点

## 范围与盘点方法

盘点来源为 `config/storage_registry.yaml`、`docs/storage/DATA_LAYOUT.md`、`docs/storage/STORAGE_ARCHITECTURE.md`、PathResolver/Repository/Service 源码及既有隔离性能报告。未枚举 `D:\NetConsoleData` 或 `D:\NetConsoleData-dev` 当前文件，因为本轮没有把正式/长期真实开发数据根纳入可写或测量范围。

## 逻辑存储层

注册表当前包含 **133 个 store**、**193 个 table rule 名称**，并使用以下数据类别：

| 类别 | 语义 | 典型旧版 NetConsole 存储 |
| --- | --- | --- |
| `OPERATIONAL_CURRENT` | 重启和正常业务所需当前态 | `devices.db` 当前设备/AP、Ground index、Online MR current |
| `HISTORICAL_RAW_FACT` | 不可变/追加式业务事实 | Ground 结构化事件、MESH measurement/event、Online MR measurement/event |
| `HISTORICAL_TREND` | 从事实计算的长期趋势 | Quick Ping stats、Ping summaries、Online MR `ping_summary` |
| `ARTIFACT_OR_RAW_FILE` | 原始证据或用户可见制品 | Ground active/raw/archive、MESH raw、Online MR raw |
| `CACHE_REBUILDABLE` / `DISPOSABLE_DERIVED` | 可从受保护来源重建的加速层 | MESH catalog/aggregate 派生层、Trackside view cache |
| `BACKUP_ROLLBACK` / `STAGING_TEMPORARY` | 回滚或中间交易材料 | database upgrade backup/staging |
| `UNKNOWN` | authority/owner/recovery 未闭合 | Ground `ping_loss_intervals`、多个 legacy/backup 存储 |

## 主要物理布局

```text
<data_root>/
├─ config/                         # site registry, storage manifest, app config
├─ sites/<site>/
│  ├─ db/devices.db                # 设备、AC/FIT-AP、轨道和 bounded history
│  ├─ db/tasks.db                  # Task current/event/result/blob
│  └─ files/rail_transit/
│     ├─ ground_unattended/
│     │  ├─ active/<date>/**       # NDJSON/JSONL 原始活动流
│     │  ├─ archives/**             # READY ZIP/manifest
│     │  └─ index.sqlite            # 当前态、索引、结构化事件、统计
│     ├─ mr_raw_mesh/<mr>/
│     │  ├─ raw/**                  # MESH 原始回显
│     │  ├─ parsed/*.mesh.sqlite    # source detail parsed DB
│     │  └─ mesh.sqlite             # aggregate/derived DB
│     └─ online_mr/<mr>/sessions/<id>/
│        ├─ raw/**                  # session raw authority candidate
│        ├─ parsed/*.sqlite         # parsed facts/projections
│        └─ session_meta.json       # session lifecycle metadata
└─ runtime/                         # logs/cache/temp/upgrade journal
```

路径权威来自 `src/netconsole/core/paths.py` 的 PathResolver；数据布局说明明确禁止按当前目录、用户目录或运行方式猜测第二个业务根。详见 `docs/storage/DATA_LAYOUT.md`。

## Authority 关系

```mermaid
flowchart LR
  RAW[原始文件 / READY archive] --> IDX[SQLite index / catalog]
  RAW --> PARSED[parsed SQLite]
  IDX --> CURRENT[当前态 / 页面查询]
  PARSED --> DERIVED[aggregate / trend / cache]
  RAW -.保留 hash/source_id.-> DERIVED
```

当前架构的正确理解不是“每个 `.db` 都是 authority”，而是每个 store/table 必须能够回溯到 producer、consumer、lifecycle owner 和 rebuildability。未知层按 `UNKNOWN_PROTECT` 处理，不能仅凭文件名、日期或大小判定可删除。

## 既有样本占用证据

以下数字来自既有 `STORAGE_V2_REPORT_FACTS.md` 的用户提供 HZL10 下载副本，不是本轮重新扫描：

| 类别 | 文件数 | 字节 |
| --- | ---: | ---: |
| Heartbeat Fleet Ping NDJSON | 7,404 | 17,121,201,451 |
| Heartbeat Fleet Ping GZIP | 7,404 | 401,986,257 |
| Heartbeat Timeline JSONL | 291 | 8,733,089,038 |
| Ground SQLite index | 1 | 2,453,962,752 |
| Ground ZIP | 13 | 11,889,143 |

这组数据说明 Ground 的主要容量驱动是 raw/timeline，而不是只看 SQLite 主文件；它不能被外推为当前所有局点或正式数据根占用。

## 盘点结论

- 存储分层已经存在，问题不是“没有架构”，而是 registry 与运行时创建点仍有缺口。
- Raw 与派生层同时保留是当前恢复/历史查询契约的一部分，不能直接以“重复文件”名义清理。
- 实际容量排行必须按 file class、source identity、压缩状态、active/archive coexistence 和 SQLite WAL/SHM 单独统计；本轮不伪造当前总量。

