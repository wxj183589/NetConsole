# Phase D0｜23 最终验收

最终状态：`PARTIAL`

## 验收矩阵

| 条件 | 状态 | 证据/说明 |
| --- | --- | --- |
| Argus 与 NC 交互/存储对照 | `PASS` | `17_ARGUS_TO_NC_DESIGN.md`；公开 Argus 存储内部仍未确认 |
| 四个 V2 标签页原型 | `PASS`（隔离原型） | `RailHistoryV2View.vue` 内四个标签页；当前是独立 Rail V2 工作台 |
| 图表基础设施复用 ECharts | `PASS` | `HistoryV2Chart.vue`、`historyV2Chart.ts`；多轴、DataZoom、事件线、null gap |
| 查询层与 UI 分离 | `PASS`（合成） | 四个独立 Adapter + `HistoryV2Result` 契约 |
| 长历史不全量加载 | `PASS`（合成） | limit、resolution、分桶 Min/Max、bounded cache |
| 原始证据可追溯 | `PARTIAL` | fixture `raw_ref` 已贯通；真实 Raw 定位未绑定 |
| 新旧结果对账 | `PARTIAL` | 对账器和隔离测试通过；真实旧版对账 `NOT VERIFIED` |
| Storage PoC | `PARTIAL` | SQLite + segmented Raw 五轮通过；Parquet + DuckDB `NOT RUN` |
| Electron 页面视觉/交互验收 | `NOT VERIFIED` | 本轮未启动真实 Electron、未连接设备、未访问真实数据 |
| 旧模块不退化 | `NOT VERIFIED` | 未修改旧业务页面/Schema/采集链；需要后续定向回归 |

## 定向验证

```text
pnpm exec vitest run src/adapters/historyV2.test.ts src/adapters/historyV2Parity.test.ts src/components/charts/historyV2Chart.test.ts src/navigation/registry.test.ts
PASS：4 files / 18 tests（D0 定向）

pnpm exec vue-tsc -b
PASS

.venv\Scripts\python.exe -m pytest -q tests/test_history_v2_storage_poc.py
PASS：2 passed

.venv\Scripts\python.exe scripts\dev\nc_storage_v2_poc.py --runs 5 ...
PASS：small/medium/large；SQLite/Raw 行数对账通过
```

## 数据和 Git 影响

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
REAL_DATA_ACCESSED=false
SCHEMA_CHANGED=false
COMMIT=NOT CREATED（按任务明确要求）
PUSH=NOT RUN（按任务明确要求）
```

本轮只新增 V2 原型、测试、PoC 和报告；保留既有 Phase C dirty 状态，不覆盖、不暂存、不提交其他修改。

## 下一阶段门槛

1. 在不改旧数据生产链的前提下，为四个 Adapter 分别接入既有只读 Service/Repository。
2. 在授权的隔离脱敏数据上跑新旧对账，覆盖来源、范围、点值、事件、缺口和归档完整性。
3. 以真实 Electron 定向运行补齐截图、交互记录、Renderer/Backend 内存和磁盘读取证据。
4. 单独评估 Parquet + DuckDB Windows x64 可部署性；PoC 通过不等于加入正式运行依赖。
5. 只有上述证据完成后，才考虑将四个原型分别嵌回现有业务页面内部 Tab；不得提前替换旧入口。
