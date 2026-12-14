# D2.2｜Rust / 新技术评估

状态：`DEFER`

## 当前证据

本机仍未发现 `rustc`、`cargo`、`duckdb`；未安装全局依赖、未修改 PATH、未制作伪 PoC。现有主要瓶颈是：

- HZL10 正式 Link 表无业务索引，冷读约 313–318 ms；
- Raw 目录重复扫描已通过 revision cache 和存在性短路显著降低；
- Renderer 主要问题是 option 重建和大数组重复遍历，已有 TypeScript 层修复；
- Python 业务语义、站点作用域和数据源隔离尚未完成真实 Electron 端到端验收。

## 决策

当前不引入 Rust、Arrow、Parquet 或 DuckDB。先完成 SQLite candidate/正式维护决策、真实 Electron 指标、旧 MESH 非空历史样本和跨局点缓存验证。

未来若仍有证据，Rust PoC 只做 Raw/JSONL/NDJSON 流式解析、时间过滤、分组聚合或降采样；必须与 Python 使用同一输入清单和字段语义，逐 Snapshot 对账 Link 数、状态、RSSI、MAC、空值和时间。

引入门槛：端到端 P95 改善至少 30%，或 CPU/峰值 RSS 至少下降 30%，并且取消、打包、故障回退和数据一致性成本可接受。单纯 Parser 加速不能自动证明页面体验变快。

