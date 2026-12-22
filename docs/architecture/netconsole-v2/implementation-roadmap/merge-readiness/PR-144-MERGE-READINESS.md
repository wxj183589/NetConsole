# PR #144 合并准备与最终核查报告

- 核查日期：2026-12-21（UTC，沙箱时钟）
- PR：https://github.com/wxj183589/NetConsole/pull/144
- 结论：**READY_WITH_BASELINE_EXCEPTIONS**（附条件，见 §11；条件须由
  仓库所有者显式接受后方可合并，本报告不执行合并）

> 说明：本报告与同目录 `README.md` 是本报告提交新增的 2 个文件；
> 计入后 PR 共 31 个文件。下文证据基线为报告提交前的 HEAD
> `f14b7a617`（其余结论对报告提交同样成立：新增文件仅为本目录
> 两份 Markdown，不影响任何代码测试结果）。

## 1. 当前 PR 基线（冻结复读）

| 项 | 值 |
|---|---|
| PR 状态 | OPEN，未合并，非 Draft |
| base | `nc-v2`（PR 创建时基线快照 `afb4e33f866e70e963058b13e3810924080b378a`） |
| 远程 `nc-v2` 最新 HEAD（复读时） | `f0287d829b6588a60ef04892c9faabcdf6bbb6b5` |
| head | `arena/27e59c2e-netconsole`，证据基线 `f14b7a617df1aff1cd74ce6066bb511792c3d210` |
| mergeable | `true`，`mergeable_state=unstable`（存在失败检查但未被强制阻断） |
| 最近完整 CI Run | 50857366135（head `f14b7a617`，completed/failure；逐项结果见 §5） |
| Codex Review | 对 `f14b7a617` Completed（18:23:27Z），`has_any_findings=false`、`has_unresolved_findings=false`，未解决线程 0 |

远程 `nc-v2` 在 PR 存续期间由 `afb4e33` 前进至 `f0287d82`
（16 commits、25 个代码/测试文件，`implementation-roadmap` 目录零重叠）。
本报告未变基、未改目标分支；合并时 GitHub 将以届时最新 `nc-v2` 计算合并结果。

## 2. PR 实际文件范围

证据基线 `f14b7a617` 时 PR 共 29 个文件，全部位于
`docs/architecture/netconsole-v2/implementation-roadmap/`，全部为 Markdown：

- 路线图正文 00~08：9 个
- 第四轮复核 review 00~07：8 个
- 第三轮原文备份 `review/originals-round3/`：9 个
- 目录门禁补充 README：3 个（roadmap / review / originals-round3）

逐文件清单经 GitHub PR files API 复读：越界文件 0；生产代码、配置、
数据库 Schema、测试代码、CI 工作流变更均为 0。本报告提交后新增
`merge-readiness/` 下 2 个 Markdown 文件（本报告与目录 README），
合计 31 个文件，仍全部在该目录内。第三轮九份备份原文未被修改
（目录内仅新增 README 说明文件）。

## 3. Electron 基线失败证据（分类 A：已确认基线失败，与本 PR 无关）

失败 job：`Electron tests, typecheck, and main build`
（Run 50857366135，job 156969964932）。

- 唯一失败注释：`apps/desktop_electron/tests/shell-contract.test.ts:141`
  `AssertionError: expected '' to contain 'desktopTheme = report.resolvedTheme'`。
- Job 步骤复核：步骤 11 `Run Electron contract tests` = failure；
  步骤 12 `Run Electron typecheck` = **skipped**；
  步骤 13 `Build Electron main and preload` = **skipped**。
  即 typecheck/build 不是失败，而是未被运行（前置测试失败阻断）。
- 根因（测试切片 bug）：测试以
  `source.slice(source.indexOf("if ('resolvedTheme' in report)"),
  source.indexOf("if (report.phase === 'failed'"))` 切片
  `apps/desktop_electron/src/main/index.ts`。实测下标：
  start=76529（赋值语句在其后 76586 处），end=19900（end 标记全局首现
  远在前文），start > end，JS 切片为空串，断言确定性失败。
  产品源码第 1773 行赋值存在且正确。
- 最新基线复测：远程 `nc-v2` 最新 HEAD `f0287d82` 与 PR HEAD `f14b7a617`
  的 `index.ts`、`shell-contract.test.ts` 逐字节相同（同一组下标
  76529/19900）；本地单测复现同名断言失败（1 failed，336ms 级别）；
  PR 相对其基线 `afb4e33` 的 Electron 文件 diff 为 0。
- 结论：该失败在最新基线与 PR 分支上必然同样发生，与文档内容完全无关；
  修复点在上游测试（切片应自 start 偏移后查找 end），不在本 PR 范围，
  本轮未改测试或生产代码。

## 4. Python Regression 失败证据（分类 B：与本 PR 无关，具体用例尚未确认）

失败 job：`Python regression without baseline debt`
（Run 50857366135，job 156969964820，17:24:42Z–18:19:38Z，约 55 分钟，
非超时；75 分钟上限未触发）。

- 步骤复核：步骤 10/11/12（Device Inventory replay、Interface Discovery
  Shadow 及其 rehearsal）均 success；步骤 13
  `Run Python regression with exact baseline deselection` = failure。
- 具体失败测试名/堆栈：**NOT VERIFIED**。完整日志下载在当前沙箱
  两次失败（日志存储主机连接 EOF），check-run annotations 仅有通用
  exit code 1，无逐用例信息。本报告不推测具体用例。
- 基线范围：`config/ci/baseline_failures.yaml`（schema 1，
  `new_finding=FAIL`）的 python 段仅登记 2 个精确 nodeid
  （均为 architecture 聚合测试，其基线另由 baseline_debt_audit 的
  73 条 architecture 条目审计）。Runner 按此清单精确 deselect 后跑
  全量，步骤 13 失败表示合并树上存在清单外失败。
- 与本 PR 无关的独立证据：① PR diff 零 Python/测试/配置变更，
  且无任何测试引用 `implementation-roadmap` 路径；文档枚举类测试
  （docs layout / directory readmes）已在 Docs job 对同一合并树通过；
  ② 近期无本 PR 的主线 push 运行（50250763320）呈现完全相同步骤图：
  步骤 10–12 success、步骤 13 failure；③ baseline-debt 审计 job
  （`--checks all`）在本 Run 通过。结论：失败存在于基线侧代码/测试，
  具体用例构成未确认，故分类 B，不冒充「已确认基线清单内失败」。

## 5. 当前 CI 状态（Run 50857366135，head `f14b7a617`）

| 检查 | 结果 |
|---|---|
| Docs, path, and diff guards | pass（README 门禁已修复） |
| Architecture contract | pass |
| Baseline debt audit and new failure detection | pass |
| Main contract smoke | pass |
| Renderer tests, typecheck, and build | pass |
| Electron tests, typecheck, and main build | fail（§3 基线测试 bug；后两步 skipped） |
| Python regression without baseline debt | fail（§4，步骤 13；用例 NOT VERIFIED） |
| Engineering hardening blocking gates | fail（聚合 job，按设计要求以上 7 项全 success） |

## 6. GitHub 分支保护与合并规则（实测）

- Classic 分支保护：GraphQL 查询 `nc-v2` 与 `main` 的
  `branchProtectionRule` 均为 `null`（无 classic 保护规则）。
  REST 保护接口对当前集成令牌返回 403（Resource not accessible by
  integration），该接口本身不可读，已如实记录、不作推测填充。
- Rulesets：仓库仅有 1 条，`main-engineering-hardening-governance`，
  条件仅含 `refs/heads/main`，规则仅 `non_fast_forward` 与 `deletion`
  （无状态检查、无审查要求）。`nc-v2` 无任何 ruleset。
- 必需审查/检查：无。PR `reviewDecision` 为空，Codex 以 COMMENTED/
  汇总评论形式完成审查，不构成 approval 门槛；checks 未被配置为
  required（实证：Electron/Python/blocking-gates 失败状态下 PR 仍为
  `mergeable=true`、`mergeable_state=unstable` 而非 `blocked`，且该
  状态在多轮失败下持续成立）。
- 合并权限：仓库所有者 `wxj183589` 权限为 admin；`nc-v2` 无保护规则
  时不存在「绕过必需检查」问题，但合并仍应由所有者授权执行。
- 结论：按 GitHub 实际规则，本 PR 当前即可合并（技术上）；工作流的
  blocking-gates 聚合失败是 CI 信号而非 GitHub 强制门槛，是否接受
  该信号下的合并由所有者决定（见 §9/§10）。

## 7. 已通过检查

- PR 范围纯净：31 个文件（含本报告）全部为 `implementation-roadmap`
  目录下 Markdown，无代码/配置/数据库/测试/工作流变更。
- Docs 门禁：本地检查器缺失 README 0、root/workspace layout PASS、
  `git diff --check` PASS；CI Docs job pass。
- Architecture contract、Baseline debt audit、Main contract smoke、
  Renderer 全套：pass。
- Codex Review（对 `f14b7a617`）：Completed，无 findings、无未解决线程。
- 历史保护：九份第三轮备份原文未改；68 项能力统计、D01/D02/D05/D07/D10
  归属、D04 规范已定口径均未在本轮改动。

## 8. 未通过检查

- Electron job：§3 测试切片 bug（基线分类 A）。
- Python job：§4 全量回归步骤失败（分类 B，具体用例 NOT VERIFIED）。
- Blocking gates 聚合：因上两项失败而 failure（其自身逻辑无独立问题）。

## 9. 可以接受的基线例外

1. **Electron（可接受，证据完整）**：失败用例、根因、下标、基线/分支
   同一性、本地复现均已确认；修复属上游测试问题，应另行立项
   （切片查找应从 start 之后开始），不应在本文档 PR 内顺带修改代码。
2. **Python（有条件可接受）**：无关性已由零代码 diff 不变性、
   步骤级证据与无 PR 主线同图失败三重证明；但具体失败用例未确认。
   接受它等价于接受「未知用例的基线失败」——建议所有者在 GitHub
   页面下载该 job 日志目检后再决定；若要求用例级确认，则本项应
   视为未决（见 §11 条件二）。

## 10. 不应接受的风险

- 不应以「CI 红了但能合并」为由跳过对 Python 未知失败的知情判断：
  未确认用例可能包含与文档无关但真实的产品回归，应由上游跟踪。
- 不应把 blocking-gates 的失败常态化：该聚合门若长期被红色合并
  淹没，将失去拦截真实回归的效力；合并本 PR 后应督促上游修复
  Electron 测试与 Python 基线清单。
- 远程 `nc-v2` 持续前进：合并时以最新基线为准；本 PR 与上游文件
  零重叠，冲突风险极低，但仍应在合并前最后复读一次 mergeable 状态。
- 本报告结论不改变 D01/D02/D05/D07/D10 待决状态，不启动
  T00/T01/T02，不授权任何后续研发动作。

## 11. 合并建议

**READY_WITH_BASELINE_EXCEPTIONS**，条件为：

1. 所有者显式接受 §3 的 Electron 基线例外（证据完整）。
2. 所有者显式接受 §4 的 Python 例外（含具体用例 NOT VERIFIED 的
   明确知悉），或先在 GitHub 页面目检日志并另行确认；在此之前
   不得把 Python 失败描述为「已确认的基线清单内失败」。
3. 合并前复读 PR 的 base/head/mergeable 与远程 `nc-v2` HEAD，
   确认无新增冲突或范围外变更。

满足以上条件后，本 PR 可正式合并；否则维持 BLOCKED 的保守口径，
等待上游修复 Electron 测试切片并更新 Python 基线/修复回归后再议。
本报告仅供决策，不执行合并。
