# Phase 5.8.4 Ground 与轨旁 AP 专项验收

## 状态

专项实现、定向回归和历史样本只读验证通过。真实设备联调、Electron 实时交互和连续现场运行待该阶段统一验收。基线为 `480fa720`，专项分支为 `codex-A/phase584-ground`。

## 改动

- Ground 历史 MESH 原文导出按原有 256 行批次读取原文。每批按站点和其引用的文件 ID 一次查询登记，保留运行和数据类型校验、归档成员校验及取消规则。复用相同文件的下一批会重新查询登记，支持运行期间状态变化。
- Ground 心跳和 Quick Ping 原始记录在时间范围两端均为空时直接通过时间筛选。有边界时保留时间解析与筛选。
- 跨批次回归覆盖 257 行的顺序、Base64 原文、缺失文件登记、缺失行号、已归档与未归档原文件，并断言每批只查询一次登记。

## 历史归档对比

读取已有隔离测试样本中的 Ground 索引和原文。以仓库 `_export_rows` 为测量边界，使用同一运行筛选，统计 MESH 解析行、具备原文的行数及原文件登记 SQL 查询次数。按导出顺序对排序键的紧凑 UTF-8 JSON 行累加 SHA-256。耗时覆盖服务读、原文解析及测量端行哈希，应用启动、进程排队、界面和输出文件写盘在测量范围外。

| 样本 | 运行 | 索引（字节） | 完整输出行 | 有原文行 | 基线登记读取 | 本轮登记读取 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| HZL9 / `hzdt-09` | `ground_20261125_e7c1aa3cdaaa` | 131,280,896 | 6,793 | 6,793 | 83 | 27 |
| HZL10 / `hzl10` | `ground_20261122_0f7e9d778582` | 6,322,176,000 | 172,644 | 172,644 | 11,615 | 675 |

| 样本 | 基线耗时范围（三次） | 本轮耗时（一次） | 输出摘要相等 |
| --- | ---: | ---: | --- |
| HZL9 | 1.074–1.360 秒 | 0.950 秒 | PASS |
| HZL10 | 约 57.147–58.788 秒 | 44.503 秒 | PASS |

同一开发机上的少量实际观测受系统缓存与并行负载影响。查询次数可直接复核，耗时仅用于说明该样本的结果。

- HZL9 样本位于 `test-data/NetConsole/real-data-20261125-hz9/NetConsoleData/sites/hzdt-09`，原文件登记状态为 `ARCHIVED`，从已登记 ZIP 读取原文。输出摘要为 `13cced2cadbdc7288ec1b42b73b659cee7331c2f8f0bba97a8f7fbd317321f47`。
- HZL10 样本位于 `test-data/NetConsole/real-data-20261125-hzl10/sites/hzl10`，本次运行的原文件登记状态为 `PENDING`，从隔离样本的原始文件读取原文。输出摘要为 `4d6ef3e923177d0e0cb34ba5c062b934b7df93ab7da75b7aa0a4504225bde49c`。
- 样本使用仓库的只读 SQLite 访问。测量前后核对索引及 WAL 的文件大小和最后修改时间。输出在内存中逐行计量。

## 定向回归

| 验证 | 结果 |
| --- | --- |
| Ground 历史归档、导出、查询、心跳回放 | PASS |
| 轨旁 AP 光衰处置履历和运行时一致性 | PASS |
| 两组共计 | 105 passed，33.60 秒，1 条 Starlette 测试依赖弃用警告 |
| 修改范围检查 | L2 |
| 修改文件 Ruff 和 Git diff 检查 | PASS |
| 真实设备 Ground 采集、轨旁 AP DOM 实采和现场长稳 | NOT VERIFIED |
| Electron UI、首次加载和页面切换性能 | 本专项 NOT RUN |

回归使用 `tests/test_ground_unattended_history_archive_query.py`、`tests/test_ground_unattended_history_export.py`、`tests/test_ground_unattended_history_query.py`、`tests/test_ground_unattended_heartbeat_playback.py`、`tests/test_ap_optical_treatment_event_history.py` 和 `tests/test_trackside_ap_runtime_consistency.py`。

读取项目技能说明后，使用 `netconsole-ground-unattended-skill` 确认归档与回放回归范围，使用 `netconsole-trackside-ap-skill` 确认光衰履历及运行时回归范围，使用 `netconsole-data-safety-skill` 约束现存隔离样本的只读验证，使用 `netconsole-change-review-skill` 检查变更影响及定向门禁。

## 数据影响

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。真实开发数据、历史归档和设备配置均无写入。
