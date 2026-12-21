# NC-V2-PRODUCTION-TEST-CO-RETIREMENT — 生产×测试同步退役机制（AR-06×AR-15）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。生产候选见 `NC-V2-PRODUCTION-RETIREMENT.csv`（PR-01..22），测试候选见 `NC-V2-TEST-RETIREMENT.csv`（TR-01..18），绑定关系见 `NC-V2-PRODUCTION-TEST-MAPPING.csv`（MAP-01..16）。

## 一、统一退役流程（每域一个退役单元）

```
V2 业务正式接管 → 新业务契约测试(T-L3)通过 → 正式调用链验收(五段证据)
→ 确认旧路径无调用者(七面清单) → 退役旧生产实现 → 退役对应旧测试
→ 完成回归(T-L0..L2 快集 + 该域 T-L3) → 更新双基线(TASK-27)
```

顺序铁律：新契约测试先行且为门；旧生产与旧测试同批退役，不存在「先删生产留测试」或「先删测试留生产」的窗口（唯一例外 TR-01/02，其目标已被既定约束否决，见 TEST-RETIREMENT-PLAN §三）。

## 二、退役单元清单（候选研究方向，满足条件前不删）

| 单元 | 生产（PR） | 测试（TR/MAP） | 触发条件 |
|---|---|---|---|
| RU-IDMAP | PR-01、PR-03 | TR-01、TR-02（MAP-01/02） | 立即（TASK-20）：目标废止，引用七面复核 |
| RU-TASKLIST | PR-06、PR-07 | TR-08、TR-10（MAP-03/04） | TASK-07 完成 + 计数探针绿 |
| RU-GROUND | PR-11（分通道）、PR-10 | TR-13、TR-05 子集、TR-06（MAP-05/11） | TASK-05 双通道 T-L3 验收后分通道退役 |
| RU-RAW | PR-21（归档一遍化） | TR-17 探针承接（MAP-06/15） | TASK-04 台账化 + 红绿探针 |
| RU-HIST | PR-13 | TR-14（MAP-07） | NC-AUD-041 一代合并 + 对账 |
| RU-SCHEMA | PR-20（域级） | TR-16（MAP-08/16） | TASK-09/10 整数切换完成 |
| RU-ENGINE | PR-12 | T-L3 承接（MAP-09） | TASK-09 整数键全切换 |
| RU-PACK | PR-14 | MAP-10 迁移 | TASK-18 包冻结+往返对账 |
| RU-TESTENTRY | PR-17、PR-18 | TR-18、TR-05（MAP-13） | 正式装配建成（TASK-01/05）后迁移入测试层 |
| RU-SHADOW | PR-15 | TR-04（MAP-14） | 定性调查后合并或退役 |

## 三、防止双向绑架

- **生产不被旧测试绑架**：旧测试若断言对象为已废止契约（TR-01/02/08 旧行为/16 常量），以「新契约测试先行」程序解除，不以「测试红」否决接管；但解除须留记录（断言差异表）。
- **测试不被行数绑架**：退役单元合并前，测试侧净行数变化须单独报告；以探针/T-L3 新增抵消减量时如实报净值，禁止以删测试凑生产精简率（任务约束）。
- **基线同步**：每单元完成后双基线（生产 TASK-27、测试 TEST-BASELINE §四）同批更新，否则下一单元不得启动。

## 四、与实施任务的绑定

TASK-20（RU-IDMAP 立即批）、TASK-07（RU-TASKLIST）、TASK-05→RU-GROUND 分通道、TASK-04→RU-RAW、TASK-17→RU-HIST、TASK-09/10→RU-SCHEMA/ENGINE、TASK-18→RU-PACK、TASK-01/05→RU-TESTENTRY。任一单元未达触发条件即保持候选状态，不提前删除（与任务书 §26 一致）。
