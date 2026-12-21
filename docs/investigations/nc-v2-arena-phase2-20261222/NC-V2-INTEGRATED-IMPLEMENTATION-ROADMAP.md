# NC-V2-INTEGRATED-IMPLEMENTATION-ROADMAP — 六专项综合实施路线（统一依赖图）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。任务全表见 `NC-V2-IMPLEMENTATION-BACKLOG.csv`（TASK-01..28）。本路线不把六项研究全部转成 RC1 门禁：按依赖分四波，RC1 必要门仅限波次 0–1 的子集。

## 一、依赖图（文字版）

```
波次0（立即、无前置）:
  TASK-27 双基线可复算 ─ TASK-20 S1退役批(PR-01/03+TR-01/02) ─ TASK-06?否(需契约)
  TASK-01 产品形态决策 ─┬─ TASK-11 身份分叉/双装矩阵 ─┐
                        ├─ TASK-12 Catalog共存方案   ├─ 内部体验版分发门
  TASK-02 预算权威 ─────┴─ TASK-05 双通道正式接线 ────┘
波次1（RC1 性能/接管门）:
  TASK-09 整数键切换 → TASK-10 四库落库 → TASK-13 交换机逐条落盘 → BIZ-08 AC(RC2)
  TASK-04 Raw台账 ∥ TASK-07 任务单实现 → TASK-06 事件批量 ∥ TASK-16 搜索下推
  TASK-15 排序/keyset ∥ TASK-24 S0/S1 基准 ∥ TASK-23 规模探针(随修复批红绿)
  TASK-18 轻量包冻结(RC1 G6门) · TASK-19 Syslog partial · TASK-26 CI轻量门(研发侧)
波次2（体验版后/RC2）:
  TASK-03 生命周期统一 · TASK-17 History一代合并 · TASK-08 QuickPing加固(随首闭环提前)
  TASK-14 取消传播 · RU-GROUND/RU-HIST/RU-PACK 退役单元 · TR 重写批(TASK-22)
波次3（RC2/RC3 与现场）:
  TASK-28 Windows安装态/长稳/设备互通 · PC-32 现场验收 · S2+ 基准档
```

并行规则：波次内无边任务可并行；文件冲突热点须单 owner 排队：`task_repository.py`（TASK-07/16 关联段）、`ground_unattended_repository.py`（TASK-15）、`v2_integer_foundation.py`（TASK-09/10 同一 schema 批）、`quick_ping.py`（TASK-08）。跨波次禁止倒置：TASK-05 不得先于 TASK-01/02；TASK-13 不得先于 TASK-09/10 的键切换设计冻结。

## 二、Codex 立即实施批（波次 0 + 波次 1 无前置子集）

TASK-01、02、04、07、20、27（设计/落码），TASK-06（待 TASK-07 状态列契约同批）、TASK-09（与 TASK-10 同批设计）。TASK-05 在 TASK-01/02 验收后启动。每项验收以 BACKLOG.csv 为准。

## 三、RC 分级对齐（不 expanded 强制门）

| 里程碑 | 必须关闭 | 明确不阻塞 |
|---|---|---|
| 内部体验版 | TASK-01、11、05（双通道）、04、07 | TASK-03/17、S2/S3 性能项、全部退役大批 |
| RC1（核心采集正式装配） | 波次0 + TASK-09/10/18/19/15/24(S1)/26 + TASK-23 探针红绿 | TASK-14（可降级为已知上界+UI 收敛中状态）、TASK-16（搜索可保留全扫但须标注存量上限） |
| RC2（完整业务+双形态包） | TASK-13、BIZ-08、RU-GROUND/HIST/PACK、TASK-17、TASK-28 的 PC-30 部分 | M34（BLOCKED，待现场数据，不入 RC2 门） |
| RC3/正式 | TASK-28 全量（PC-30/31）+ PC-32 现场 | — |

## 四、证据缺口与后续独立验收依据

本路线每项任务的验收判据均已在 BACKLOG 与各设计文档中写明（计数断言/红绿探针/五段证据/双装矩阵/基准档位），供后续独立审计按同一判据复核（E4 项须 Windows/现场执行后回填）。未决证据：展开用例与套件耗时（待 collect）、取消收敛数值（TASK-14 夹具）、复制一致性（BIZ-16 故障注入）、PERF-17/20 定量（S2 基准）。

## 五、结论一句话

最短路径 = 形态（01）→ 预算（02）→ 双通道（05）→ 键库（09/10）→ 逐域，性能三件套（04/06/07）与排序修复（15）并行先行；退役全部后置于接管验收，50% 以 35–46% 可信区间分批兑现，测试侧以探针与 T-L3 补强后再行精简。
