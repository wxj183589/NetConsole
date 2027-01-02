# NetConsole V2 实施路线图（implementation-roadmap）

> 历史评估。NetConsole V2 是唯一正式产品，研发、集成和交付以 `nc-v2` 为准。V1 仓库、提交与原始数据只读保留，批量历史导入暂缓。

## 用途与边界

本目录保存 NetConsole V2 第三轮实施路线图（00~08）及第四轮独立复核
（`review/`）文档，基于《NetConsole V2 总体架构与详细设计规范》、轨旁 AP
业务规范与 `nc-v2` 代码证据编制，用于施工拆分、依赖与验收安排。

本目录文档不是新的架构规范，不产生架构决策：规范冲突与决策归属以正式规范
及 08 决策登记册为准，待决事项须经用户拍板。本 README 仅为目录索引，
不构成规范或决策条文。

## 主要入口

- `00-OVERVIEW.md`：总览（完成度口径、阻断问题、阶段划分）。
- `01-IMPLEMENTATION-BASELINE.md`：代码基线身份与证据等级。
- `02-CAPABILITY-GAP-MATRIX.md`：能力差距矩阵（68 项，逐行计数口径见 §9）。
- `03-HISTORICAL-DELIVERY-RECONCILIATION.md`：NC-FIELD 历史交付对账。
- `04-DEPENDENCY-GRAPH.md`：任务依赖 DAG。
- `05-PARALLEL-EXECUTION-PLAN.md`：并发通道与文件所有权。
- `06-ACCEPTANCE-MATRIX.md`：逐任务验收矩阵。
- `07-PRIORITIZED-IMPLEMENTATION-ROADMAP.md`：优先级路线图（任务 T00~T21）。
- `08-DECISION-REGISTER.md`：决策登记册（D01~D12）。
- `review/README.md`：第四轮复核索引（含第三轮原文备份说明）。

## 依赖关系

能力与红线映射、场景与任务映射见 02 文档附录；历史交付状态以 03 文档
及 `review/02` 复核为准。NC-FIELD 历史任务（028~067）与本目录能力项
（68 项）是两套口径，不得混计。

## 数据与状态

本目录只保存版本化文档证据，不保存原始现场数据、凭据或正式设备回显。
第三轮原文备份位于 `review/originals-round3/`，属历史保留性质：
不得修改、覆盖或删除，当前口径以本目录修正后正文与附录为准。

## 测试与修改

修正采用追加附录/增补节并标注方式，原文可由备份逐字还原。对外引用
统计或状态前须回读对应正文现行口径，勿引用备份中的历史快照数字。
