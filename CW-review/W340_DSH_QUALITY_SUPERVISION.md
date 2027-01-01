# W340｜DSH 研发质量监督审计

## 1. 审计结论

- 审计时间：2027-01-01
- 当前正式基线：`github/nc-v2@d6042340c5e1164765ee2ff3b2db423ce50831e4`
- 监督范围：DSH 可见的远端成果状态、主线集成状态、DevStatus 交接证据和验收状态表达
- 结论：`PARTIAL`
- 需要整改的确定问题：存在多个 FIT-AP 相关远端成果处于 `PUSHED/NOT INTEGRATED`，且旧 A193/A194 与当前基线移植栈之间缺少统一的集成映射。
- 不能由本轮证据确认：空闲智能体未分配、重复任务数量、全局等待、跨工作树修改，以及未经验证的生产代码已经合入。

CW 只记录可回读证据，不代替 DSH 调度或生产研发。DevStatus 当前 checkout 不是实时智能体遥测源，且包含历史交接内容和未提交修改；因此本报告不把历史文本推断成当前运行状态。

## 2. 可证的执行质量问题

### F1｜PUSHED 成果长期未进入正式主线（已确认）

以下远端分支在本轮 GitHub 回读中可见，但其候选提交对 `github/nc-v2` 仍由 `git cherry` 标记为 `+`：

| 线路 | 远端 HEAD | 证据状态 |
|---|---|---|
| A193 | `32a14df1506aa84a887246e31cadccdcb0fdf4c4` | PUSHED；原提交未集成 |
| A194 / PR #163 | `a9014cdfd341962e5c75638e6e6d6d9553a14248` | PUSHED；PR OPEN/DRAFT；未集成 |
| A202 | `0ee9edff810255b04c1039c45f4482f5eea597dc` | PUSHED；当前基线移植栈未集成 |
| A203 | `f448e5a3430dc89ae1bc9990b773f7bb95590212` | PUSHED；未集成 |
| D198 | `d677718293237cc68d35cf1113d392e96eda9d58` | PUSHED；Renderer 预激活消费者，未集成 |

A202 的首个提交 `a0949c9df2b74d536748e5ad9aa1c414ef326ca8` 明确复制/移植 A194 的基础到较新基线。这是有价值的当前候选，但不是 A194 原提交已经集成。若任务账本只记录“候选已推送”，而不记录“原 SHA、移植 SHA、正式主线 SHA”的关系，后续容易重复集成或误报已集成。

### F2｜集成状态和验收状态必须分层（已确认风险）

PR #163 的 `mergeable=true` 只能说明 GitHub 认为文本合并可行；它仍为 `OPEN/DRAFT`，不等于 `INTEGRATED`。A202/A203/D198 的分支存在，也不等于生产 API、Renderer 正式入口、四库持久化或 Windows 产品验证已经完成。

本轮没有把以下任何状态提升为通过：

- FIT-AP 分表已经进入 `github/nc-v2`；
- Product 持久化链路已经接管；
- AC 管理页面已经接入 D198；
- Dynamic、Tasks、History、Raw/Facts 已完成 FIT-AP 接管；
- Electron/Windows、真实设备或现场验收已完成。

### F3｜当前无法确认 DSH 运行调度质量（未验证）

本轮未获得可证明以下事项的实时证据：

- 当前是否存在空闲智能体却未分配任务；
- 是否存在同一范围的大量重复任务；
- 是否存在单个阻塞扩大为全局等待；
- A-F 当前真实运行/空闲/阻塞状态；
- 是否修改了其他工作树；
- 是否有未经验证的生产提交已经合入。

DevStatus 文件中包含历史日期、历史主线 SHA 和旧状态记录，且当前 DevStatus 工作树有未提交交接修改；它不能替代本轮 GitHub 和工作树实时回读。该边界本身应在后续监督中保留，不能用“没有发现”代替“已证明不存在”。

## 3. 最小整改建议

1. DSH 在每次集成前先读取最新 `github/nc-v2`，并为每个候选维护 `source SHA → current-base port SHA → integrated nc-v2 SHA → consumer regression SHA → Windows/field evidence` 映射。
2. 对 A193/A194 与 A202 做一次去重决策：当前基线优先评估 A202 的移植栈，不要直接叠加旧 A193/A194。
3. 在任务账本中将 `PUSHED`、`OPEN/DRAFT`、`INTEGRATED`、`AUTOMATED VERIFIED`、`WINDOWS VERIFIED`、`FIELD VERIFIED` 分成不可互换的状态字段。
4. 集成后立即回读主线 SHA、文件 blob、受影响消费者和定向测试；没有这些证据时保持 `NOT VERIFIED`。
5. 对 A203/D198 标注依赖顺序，避免普通设备读隔离和 Renderer 组件在后端/API/正式页面入口尚未闭合时被单独宣称完成。
6. 由 DSH 主控补充当前批次的实际 Worker 状态和任务去重证据；CW 不代替调度器生成或修改该状态。

## 4. 监督验证矩阵

| 检查项 | 状态 | 证据 |
|---|---|---|
| 最新 `github/nc-v2` 回读 | `PASS` | `d6042340c5e1164765ee2ff3b2db423ce50831e4` |
| 远端候选和 PR 回读 | `PASS` | A193/A194/A202/A203/D198、PR #163 |
| PUSHED 未集成队列 | `PASS` | 候选提交对主线仍为 `git cherry +` |
| 当前基线移植映射 | `PARTIAL` | A202 记录了 A194 来源，但尚无正式主线映射 |
| 空闲智能体/重复任务/全局等待 | `NOT VERIFIED` | 无当前可靠遥测 |
| 跨工作树修改 | `NOT VERIFIED` | 本轮未获得全体 Worker 工作树的实时证据 |
| 未验证生产代码合入 | `NOT VERIFIED` | 需 DSH 集成账本和主线合并后消费者证据 |
| Windows/真实设备/现场验收 | `NOT RUN` | 不属于本轮远端分支监督的已完成证据 |

## 5. 交接边界

本报告只新增 CW 审计文档，不修改生产代码、数据库、正式主线、DSH 工作区或 ROG 工作区。W340 后续仅在出现新的可验证执行证据或新的集成状态变化时增量更新；没有变化时只更新检查状态，不重复生成空报告。
