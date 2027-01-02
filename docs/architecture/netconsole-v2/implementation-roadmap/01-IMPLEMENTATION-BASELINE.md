# NetConsole V2 第三轮实施路线图 · 01 基线与身份确认

> 历史评估。NetConsole V2 是唯一正式产品，研发、集成和交付以 `nc-v2` 为准。V1 仓库、提交与原始数据只读保留，批量历史导入暂缓。

> 状态：只读分析交付。生成于工作区代码真实状态核查之后；不修改生产代码、
> Schema、配置与既有交付记录。本目录共 9 个文件（00 总览 + 01~08）。
> 任务编号 T01~T21、能力编号（RUN/DAT/COL/BIZ/XCH/PERF）、决策编号 D01~D12
> 在全套文档中统一引用。

## 1. 仓库与分支身份（2026-12-21 实测）

| 项 | 实测值 |
|---|---|
| 远程仓库 | `origin = https://github.com/wxj183589/NetConsole.git` |
| 正式研发分支远程 HEAD | `origin/nc-v2 = cbb259d4b083a5c1c14f200d580af5466afccd68`（2026-12-22 00:43 +0800，`Merge commit '67b49a1…' into HEAD`）；以 `git ls-remote origin nc-v2` 与 fetch 的 `FETCH_HEAD` 双重确认 |
| 当前工作分支 | `arena/27e59c2e-netconsole`（Arena 会话分支，**不是**正式 `nc-v2`，本轮按会话约束不切换、不推送） |
| 当前工作树 HEAD | `c3db7c06a453412ad38cbee533fabfbdc7e370fb`（2026-12-22 00:21，`整合 Windows 隔离环回验收的正式 Quick Ping 有限进程桥`） |
| 产品版本 | `v1.5.29`（`src/netconsole/core/version.py`，HEAD 与远程 nc-v2 一致） |
| 祖先关系 | `git merge-base HEAD FETCH_HEAD = c3db7c0`；`HEAD` 是远程 `nc-v2` 的**直接祖先**；`git rev-list --left-right --count HEAD...FETCH_HEAD = 0 / 3585`（第三轮快照；第四轮复核为 0/3593，见 §5）——本地落后、本地无自有提交、无分叉 |
| 3585 提交的实质 | 第二父 `67b49a146` 一侧有 3580 个提交（平行研发线），但与本分支树内容高度重合：`git diff --stat HEAD FETCH_HEAD` 净差异仅 **18 个文件、+1801/−28（第三轮历史快照，`cbb259d` 时点；第四轮复核已更新为 28 文件、+2635/−111，基线 `afb4e33`，见 §5）**，全部位于 Persistent Catalog / Static 导出 / 整数轨旁交换机 TEST 范围（见 §2） |

### 1.1 `c3db7c0` 的基线归属

`c3db7c0` 是前两轮 Arena 审计（全仓审计、规范逐项核查）使用的 HEAD，现确认它同时是
远程正式分支 `nc-v2` 在 2026-12-22 00:21 的状态，00:43 被远程新 HEAD 以合并方式继承。
即：**前两轮结论基于正式分支的真实祖先提交，不是 Arena 私有分叉**。本轮差距矩阵基于
当前工作树（`c3db7c0` 内容）；远程多出的 18 文件差异（第三轮历史快照）在 §2 逐项登记（第四轮 28 文件口径见 §5），登记为
「远程已前进、本工作树未同步」的增量，不改变矩阵状态判定（均为 TEST/运营方工具域）。

### 1.2 远程 18 文件差异清单（`git diff --name-status HEAD FETCH_HEAD`，第三轮历史快照；第四轮 28 文件更新见 §5）

新增：`apps/desktop_electron/scripts/persistent-catalog-export-action.{mjs,d.mts,test.mjs}`、
`src/netconsole/application/rail_transit/{v2_integer_trackside_switch.py, v2_static_catalog_publish.py}`、
`src/netconsole/repositories/v2_integer_switch_lldp_test.py`、
`src/netconsole/storage/v2_windows_integer_trackside_switch_raw.py`、
`tests/test_v2_integer_trackside_switch_application.py`、`tests/test_v2_static_catalog_publish.py`。
修改：`persistent-catalog-launch.{mjs,d.mts}`、`src/main/persistent-catalog-entry.ts`、
`config/storage_registry.yaml`、`backend/v2_persistent_catalog{,_child}.py`、
`repositories/v2_persistent_catalog.py`、`tests/test_v2_persistent_catalog.py`、
`tests/test_v2_persistent_collector_lease.py`。

结论：默认 Electron 入口、Legacy 路径、Ground 正式链、任务中心、轨旁 12 列等文件
**不在差异内，即远程与本地逐字节一致**，前两轮对这些域的结论原样适用。远程新增的
Static 快照导出与整数交换机采集均属 TEST/运营方只读工具域（按其命名与 Catalog 门禁），
在矩阵中记为对应能力的 TEST_ONLY 增量，同步前不升级任何状态。

## 2. 审计基准与证据可信度

| 基准 | 身份/位置 | 本轮用途与可信度 |
|---|---|---|
| 《总体架构与详细设计规范》MD，2478 行 | 附件原件，SHA-256 `2b16a400…3398f`，与 `V2-ARCHITECTURE-COMPLIANCE-MATRIX.md:150` 登记一致 | 30 章、A01~A25、T01~T20、§25.3 性能阈值、§29 待决项的唯一文本依据 |
| 《轨旁 AP 业务规范》HTML，16 节，2026-12-19 | 附件原件，SHA-256 `3a20bff3…f6108` | 12 列、规划独立、首次发现、并发、时间语义的业务验收依据 |
| 符合性矩阵（522 行） | `docs/architecture/netconsole-v2/V2-ARCHITECTURE-COMPLIANCE-MATRIX.md` | 滚动台账（至 2026-12-20），作线索与历史证据索引；其状态结论均已用代码复核，未直接采信 |
| 产品执行台账 | `docs/architecture/netconsole-v2/V2-PRODUCT-EXECUTION-MATRIX.md`（2026-12-21） | **现行正式任务分解（PC-00~PC-32、RC1/RC2、R0~R3）与最新口径**（正式 V2 不读旧库、不迁移旧历史；车辆模型暂停至现场数据积累；PC-22 自动续补 BLOCKED）。本路线图任务与该台账对齐，不另创编号体系 |
| C15 迁移台账（34 项） | `C15-module-migration.md`（KEEP 6 / REUSE 13 / REFACTOR 13 / DEPRECATE 2） | 模块级切换权威；M01~M34 状态为底座相邻/隔离接入/局部接入/未切换，**无一完成默认生产切换**（其原文） |
| B 系列（10 份） | `B01-data-contract`（冻结 v1）、`B04-recoverable-batch-journal`、`B09/B10/B11/B12/B13` | 数据契约、批次日志、历史状态与映射依据 |
| C 系列（14 份） | `C01-collection-engine`（含 PC-10 TCP/UDP 传输契约）、`C03/C06/C07/C09/C11/C12/C14/C15` | 统一采集合同、资源准入、封段与传输依据 |
| D 系列（32 份） | `D02/D04~D34` 切片记录 | 逐切片真入口登记（只读终态、回放、冷恢复、删除保留等） |
| E 系列（24 份 + results.json） | `E02~E24` 性能与治理研究 | 局部基线（同输入 P50 对比、查询次数、代码行数口径）；均声明未设默认、非整机结论 |
| NC-FIELD 记录 | `docs/investigations/nc-field-020-027-20261217/`（修复报告 + 真实验收 + 028~067 台账）；018/019 审计修复脚本 | 020~027 已用代码复核（见 03 文档）；028~067 为 DESIGN_PENDING 台账 |
| 测试规范 | `docs/testing/BASELINE.md`（FAST/CONSUMER/FULL、`scripts.quality.local_gate`） | 06 验收矩阵的命令与分层依据 |

### 2.1 证据缺失（明确不补写）

- NC-FIELD-013~017、068：仓库内无独立交付文档（仅矩阵与调查文档提及），068 仅矩阵
  一行登记。069：仅 `docs/investigations/nc-core-collection-performance-20261218.md:41`
  称「既有独立证据」，原件不在本仓可见范围。
- 《完整可视化版 HTML》第 46 图 R0~R9 原始表：MD 仅有入口，仓库内无该 HTML 文件；
  R 定义以符合性矩阵转录为准，属性=二手证据。
- `NetConsole-V2-Module-Mapping.xlsx` 原件不在仓内，仅 C15 登记其 SHA 与行号。
- 杭9/杭10 独立可信 SHA、真实 23.45GB 数据集、Windows ROG 原生验收日志：均为文档
  登记引用，本轮沙箱不可见、不可复现，只能记为「文档证据」等级（见 06 文档证据等级）。

## 3. 本轮范围与方法

- 代码范围：`src/netconsole/`（backend、services、repositories、storage、core、
  application）、`apps/desktop_electron/`、`apps/desktop_renderer/`、`tests/`、
  `scripts/`、`config/storage_registry.yaml`。
- 方法：以符号级 grep + 调用链追踪核实每个能力（不凭文件名）；对照矩阵/C15/执行台账
  的滚动登记找差异；远程差异用 `git show/diff FETCH_HEAD` 对照而不切换分支。
- 状态口径（02 文档）：DONE / PARTIAL / TEST_ONLY / SHADOW_ONLY / NOT_IMPLEMENTED /
  NOT_VERIFIED / DESIGN_PENDING，以 **V2 正式接管** 为判定基准；Legacy 已交付业务
  能力在「已有」栏注明、状态栏按接管缺口判定，避免把 TEST 证据升级为正式完成。
- 执行边界：遵守任务「十、严格执行约束」——仅新增本目录文档；不提交、不推送、
  不建 PR；不运行写数据库的测试。定向只读测试的真实结果登记于 06 文档 §1。

## 4. 基线结论（一句话）

当前代码是「**Legacy 正式产品单轨发行 + V2 整数/采集底座 TEST 并行**」的双轨状态；
远程 `nc-v2` 仅在 Catalog TEST 工具域继续前进。路线图的本质不是从零开发，而是
**逐域把已验证的 TEST 底座接到正式入口、补齐中间契约、并按依赖顺序切换默认**，
同时保护已交付的 Legacy 业务成果不被重写（见 03 文档）。

---

## 5. 第四轮复核修正（2026-12-22，覆盖 §1 的远程数字，原文保留）

复核时再次 fetch：远程 HEAD 已再前进为
`afb4e33f866e70e963058b13e3810924080b378a`（00:50，`Merge commit 'da35b086…' into HEAD`），
`merge-base` 仍为 `c3db7c0`，差距 `0 / 3593`。净树差异更新为 **28 个文件、+2635/−111**，
新增文件为：`application/rail_transit/v2_persistent_quick_ping_facts.py`、
`repositories/v2_integer_quick_ping_facts.py`（远程在本地文件外新增两个同名域文件，
登记时以远程树为准核对，勿与本地 `storage/v2_integer_quick_ping.py` 混淆）、
`config/architecture/direct_sql_access.yaml` 修改，以及
`v2_persistent_quick_ping_{raw,runner}.py`、`electron_integer_heartbeat.py`、
`repositories/v2_integer_heartbeat_test.py`、`services/ground_unattended/heartbeat_v2.py`
的修改。判定不变：仍全部位于整数 TEST/Persistent 域，核心结论适用；
但这证明 T00「同步基线」是滚动任务，路线图启动前须冻结到具体 SHA 并复跑 §06-§1 套件。
另两点组织事实补记：唯一正式主线为 GitHub `nc-v2`，`main` 保留、不合并、不改
（`V2-PRODUCT-EXECUTION-MATRIX.md:5`）；正式产品验收环境为真实 Windows 11
（不使用 WSL2），云端仅承担代码与隔离测试（05 文档附录有逐任务执行位置）。
