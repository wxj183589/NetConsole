# Phase D0｜21 Storage V2 PoC

状态：`PARTIAL`（SQLite + segmented Raw 隔离实测完成；Parquet + DuckDB 未安装）

## 运行边界

脚本：`scripts/dev/nc_storage_v2_poc.py`

运行命令：

```powershell
\.venv\Scripts\python.exe scripts\dev\nc_storage_v2_poc.py --runs 5 --output docs\research\nc-storage-startup-audit\phase-d0-storage-poc.json
```

脚本只在系统临时目录创建合成 SQLite 和 GZIP 分段 Raw；不读取 `D:\NetConsoleData`、`D:\NetConsoleData-dev`，不写入正式数据库，不引入运行时 DuckDB。

## 分层结论

- SQLite：结构化事实、时间范围读取和索引仍适合作为当前主路径。
- Raw：Manifest + 分段文件可以按时间段裁剪；读取成本随命中段数增加。
- Parquet + DuckDB：接口位置和对比脚本已预留，但本机缺少可选 `duckdb/pyarrow`，本轮 `NOT RUN`。
- Storage V2 不应在 D0 迁移旧 Schema 或替换正式数据库。

## 合成结果（5 轮，单位 ms；p50）

| 规模 | 首页 SQLite | 1h SQLite/Raw | 24h SQLite/Raw | 7d SQLite/Raw | 30d SQLite/Raw |
| --- | ---: | ---: | ---: | ---: | ---: |
| small 2,000 | 0.51 | 0.59 / 0.65 | 1.92 / 1.92 | 2.69 / 2.53 | 2.49 / 2.50 |
| medium 10,000 | 1.19 | 1.28 / 0.68 | 2.49 / 1.91 | 7.05 / 6.18 | 7.18 / 6.13 |
| large 30,000 | 2.61 | 2.80 / 0.76 | 4.09 / 1.93 | 8.48 / 6.25 | 9.02 / 6.22 |

SQLite 和 Raw 每个范围的记录数在脚本中逐次对账；最大 `tracemalloc` 峰值约为 659 KiB（本合成 Python 查询进程，不是 Electron 或后端生产内存）。Parquet + DuckDB：`NOT RUN`，原因是可选依赖未安装。

## 限制

这是隔离小规模 micro-benchmark，不是生产 SLA，也不能代表真实数据库、磁盘、Renderer 或 Windows 安装态表现。要进入下一阶段，需在用户明确授权的脱敏/隔离数据上增加窗口裁剪、磁盘读放大、Renderer 点数和真实 Adapter 调用链测量。

安全证据：`PRODUCTION_DATA_MODIFIED=0`；`DATABASES_REMOVED=0/0`；`real_data_accessed=false`。
