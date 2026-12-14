# Phase C｜13 Isolated Benchmark

状态：`PASS`（合成隔离 micro-benchmark）；正式真实数据基线：`NOT VERIFIED`

## 口径

工具：`scripts/dev/nc_storage_startup_phase_c_benchmark.py`

执行：

```text
\.venv\Scripts\python.exe scripts/dev/nc_storage_startup_phase_c_benchmark.py --scale all --runs 5
```

每种规模、每个操作 5 次。所有 fixture 位于 NetConsole Workspace 下的临时隔离根，进程结束后由临时目录生命周期回收；没有打开正式数据根、没有设备连接、没有真实凭据、没有网络采集。

## Fixture 规模

| 规模 | device synthetic rows | Ground rows | Quick Ping manifests | Online MR sessions | MESH profiles | raw NDJSON lines |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| small | 100 | 100 | 10 | 10 | 1 | 1,000 |
| medium | 1,000 | 1,000 | 50 | 50 | 3 | 5,000 |
| large | 5,000 | 5,000 | 200 | 200 | 8 | 20,000 |

## P95 wall time（ms）

| 操作 | small | medium | large |
| --- | ---: | ---: | ---: |
| `Database.initialize`（已有合成 devices.db） | 7.768 | 8.770 | 8.031 |
| Ground repository initialize | 7.762 | 9.695 | 7.237 |
| Quick Ping manifest restore | 7.074 | 8.567 | 34.447 |
| Online MR session list | 3.064 | 12.261 | 50.001 |
| MESH catalog backfill | 241.688 | 33.918 | 78.212 |
| Ground raw NDJSON scan | 0.213 | 0.454 | 1.466 |

MESH small 轮次受固定初始化成本和 Windows 文件/SQLite cache 影响，不能解读为严格单调曲线；但它仍是每轮最重的合成操作。Online MR 和 Quick Ping 随目录/manifest 数量增加的增长更稳定。

## SQLite 与查询计划证据

- 合成 devices.db：small/medium/large 分别约 1.30/1.39/1.84 MiB，WAL，317/340/450 pages；
- Ground `index.sqlite`：约 0.63/0.90/2.12 MiB，WAL，153/219/518 pages；
- Quick Ping run list 的 `EXPLAIN QUERY PLAN` 使用 `idx_ground_quick_ping_runs_list (site_id=?)`；
- benchmark 输出保留每种规模的 bytes、page count、freelist、journal mode 和 plan；
- 未执行 `VACUUM`、checkpoint、删除、压缩或真实库备份。

完整机器可读结果：`phase-c-benchmark.json`。详细阶段流：`phase-c-startup-profile.jsonl`。

## 重要限制

这些是 process-warm、synthetic-only 的 micro-benchmark；没有证明 OS cold cache、Electron full startup、Renderer interactive、真实多局点规模或真实并发写入表现。报告中的数字只用于本轮相对排序和下一轮实验设计。
