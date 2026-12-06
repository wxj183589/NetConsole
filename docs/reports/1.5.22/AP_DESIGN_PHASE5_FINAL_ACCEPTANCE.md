# NetConsole 1.5.22 AP 布点设计四期 Phase 5 验收

[PR #133](https://github.com/wxj183589/NetConsole/pull/133) 沿用基线 `e6b022e6`，候选代码提交为 `9a9509fb`。验收对象是杭州地铁 9 号线二期，工作簿包含 190 台设计 AP。

**状态为 PARTIAL。** 草稿写入、发布版隔离、原生 PDF 和双分辨率验收通过。Workspace Layout 的既有违规阻断 Full Gate，Windows 系统打印预览未出现。

## 修复内容

- 保存普通备注只修改该点位的备注和版本审计记录。区间派生限于新增及定位字段变化的 AP。导入来源和未配置的间距规则在保存备注时保持原样。
- 区间 PDF 校验使用保存版本的实际工程投影，可导出由工程轴推导的端点区间。PDF 正线图增加图例与物理区间分界刻线，保持原投影比例。
- 辅助线的端点名称向绘图区内换行显示。左右存车线标注“端点资料待补充”，保留源表覆盖范围及原始 AP 里程。

## 真实草稿写入和版本隔离

SQLite 通过只读连接为真实开发库的单个 `hzdt-09` 站库建立备份并生成独立可销毁运行副本。Electron 的活动数据根位于 Workspace 的 `test-data/NetConsole`。

原库文件测试前 SHA-256 为 `bcbdc5f725594b0ac4fe8aa997e12dfd82a178abd6d58dce026b035614c66933`，隔离备份开始时为 `370737aa693873a33f957fc07c632378ab0eadac4decd6d33cdf55e6d1368290`。SQLite 备份记录为 100 张表，`quick_check=ok`。未复制站点目录、WAL 或整个数据根。

原始 V1 为已发布、修订 2，V2 为草稿、修订 1。通过 Electron 点位编辑器在 1920×1080 与 2560×1440 分别修改 `ZAP22-01` 的备注，保存接口两次均返回 HTTP 200。V2 仍为草稿，修订 1→3。逐字段核验中，设计数据只有该 AP 备注发生预期变化。190 个 UUID、AP 编号、里程、归属和原有来源保持一致，无重复或丢失。V1 的完整版本指纹前后均为 `c32870bab6780ec169e8fc4c1af2996a5abee44f58a76475d03da070b1e9bdf5`。

通过系统工作台的应用重启执行完整 Electron 和后端重启。生命周期日志记录后端停止与应用恢复，重新读取的 V1 和 V2 两个快照与重启前逐字段相同。V1 仍从只读预览进入，V2 可在版本对比看到一条备注修改。

正式开发站库测试后 SHA-256 与测试前一致。生产数据库及原始工作簿零写入。按清单删除五个测试数据库和十个 SQLite 边文件。自动审查拒绝递归删除整个运行目录，运行日志及其余隔离产物留在 Workspace。原有工作树和其他任务目录保持原状。

## 原生 PDF

五种报告均通过 Electron 的系统另存对话框保存。原生文件和对应任务中心制品逐字节及 SHA-256 一致。Poppler 打开并渲染为 A4 横向，分别为全线 16 页、车站 4 页、端点物理区间 2 页、工程条件 3 页、场段 3 页。逐页抽查结果覆盖中文、方向、站名、图例、分界、AP 表及场段数量。原始项目未配置库内或场站内计数，场段报告列出源记录的 9 个出入线点位。

Electron 打印按钮生成了含 249 条表格记录的打印布局。打印 CSS 使用 A4 横向和 10 mm 页边距，表头设置为按页重复、单行和工程轴避免拆页。实际 `window.print()` 尝试未显示可捕获的系统预览，界面测试使用打印媒体及调用记录核对布局。系统分页预览、实际缩放和实体打印未验收。

## J18 断链审计

J18 是文本单元格。源两端里程差为 137.175 m，说明为 2.175 m，差额 135.000 m。保留源文本、相邻公式及缓存、六条已核验修正和原警告。左线预览长度 9993.301 m，J18 仍待工程资料确认。 [独立审计](../../investigations/AP_DESIGN_J18_CHAINAGE_AUDIT.md)

## 门禁

- Workspace Layout FAIL。存在一处未注册工作树目录和四处历史非标准临时输出目录，详见证据日志。Full Gate 在目录前置门禁退出，既有目录保持原状。
- Architecture 12/12，Main Contract 12 项，TypeScript、Renderer 生产构建、Ruff 和 Git diff 检查均已独立通过。
- Renderer 全量本机 252 文件、1814 项通过，同版本 GitHub CI 通过。原基线 GitHub Windows 用例 Mesh 指针计时平均 0.0386 ms、最大 17.9118 ms，前序四期 CI 为 0.0196 ms、最大 1.2995 ms。Mesh 实现、测试和 10 ms 阈值未改动，本机同池配置复跑通过。
- Python 在固定提交、隔离数据根及与 CI 一致的运行模式下全量复跑，6217 通过、4 跳过，基线排除 0。首轮运行期间提交变化，生产维护及构建元数据一致性用例出现失败，固定提交后复跑已消除。原基线和中间提交的 GitHub 运行被同 PR 的新提交取消。[候选 CI](https://github.com/wxj183589/NetConsole/actions/runs/47566844552)
- GitHub Windows Python 全量日志为 6213 通过、8 跳过，pytest 耗时 41 分 56 秒。作业包含安装和构建，到达 45 分钟上限后取消。后续提交将该作业预算调整到 55 分钟，测试配置保持原值。

## 证据入口

- 从 Workspace 的 `reports/tests/ap-design-phase5-line9-closure/README.md` 打开截图及证据索引。Electron、数据库与原生导出明细位于其 `final-9a9509fb` 子目录。
- 双分辨率截图包括 `saved-1920x1080.png`、`saved-2560x1440.png`、`auxiliary-endpoints-1920x1080.png`、`auxiliary-endpoints-2560x1440.png`。原生 PDF 请求、文件名及哈希见 `electron-pdf-only.json`。
- 全量回归、门禁日志及 PDF 抽检渲染位于 Workspace 的 `reports/tests/ap-design-phase5`。
- 代码以正常快进方式推送至 `codex-A/ap-design-real-line9`。主线合并及发布不在本轮动作范围。

## 2026-12-06 收口复验

**状态：PARTIAL。** 用户将打印从本轮范围移除，原打印实现保持原样；上方 Phase 5 的打印状态不变。以下证据属于本轮新增验证，不把历史基线当作本轮重新通过的结果。

### 1. Full Gate

原工作区复验 `python -m scripts.check_workspace_layout` 仍为 `FAIL`，与上一轮相同的五处违规：

| 路径（相对 Workspace） | 规则与归属 | 本轮处理 |
| --- | --- | --- |
| `worktrees/ui-stage5-package-candidate` | 未注册 Git Worktree；维护记录仍标记 `ACTIVE`，目录内有 `.venv` 链接 | 保留，不回收其他任务 |
| `temp/organization-classification-electron-runtime` | 非标准 temp 容器；31 个运行文件 | 保留，归属未授权迁移 |
| `temp/organization-classification-interval-20261205` | 非标准 temp 容器；单库及 WAL/SHM 共 3 文件 | 保留，不移动数据库 |
| `temp/station-ap-candidate-runtime-20261205` | 非标准 temp 容器；31 个运行文件 | 保留，归属未授权迁移 |
| `temp/station-ap-runtime-20261204` | 非标准 temp 容器；33 个运行文件 | 保留，归属未授权迁移 |

五处均位于产品仓库外、非本轮创建且不受产品 Git 跟踪。主仓库的 `git worktree list --porcelain` 未登记第一处。没有变更检查规则、例外清单或门禁阈值。干净 Worktree 检查：`NOT RUN`，因为规范要求 Worktree 位于同一 Workspace，检查器仍会扫描上述共享容器；它不能作为原工作区 Full Gate 的替代 PASS。

本机 Full Gate 完整执行结果：`FAIL`，仅 `workspace-layout` 一项失败。`root-layout`、`renderer-full`（252 文件 / 1815 项）、`python-full`（6217 通过 / 4 跳过）、`electron-contract`（43 文件 / 345 项）、`architecture-guards`、`main-contract-smoke`、`ruff-full`、`docs-path-guards`、`git-diff-check` 均 PASS。完整日志位于 Workspace `reports/tests/ap-design-phase5-closure-20261206/local-gate-full-final.log`。

### 2. 车站显示与回归

- 展示层采用全线总览和车站聚焦两种状态。聚焦范围由已保存工程投影的相邻站锚点裁剪，AP 使用同一投影坐标；默认横向阅读尺度和线路纵向空间增大，选站后自动居中。只改 Renderer 显示组件，不改 AP 数据、后端计算、PDF 数据源、版本保存与比较。
- 定向 Renderer 测试 2 文件、20 项通过；Renderer TypeScript 和生产构建通过。车站聚焦测试覆盖相邻区间、AP 比例位置、当前站强调与恢复全线。
- 真实 1920×1080、2560×1440 下的新版组件交互；康泰路站、兴元路站、塘栖站逐站聚焦；V1/V2 新版回归；原生另存复验：`NOT VERIFIED`。本轮没有写入数据库或原始 Excel。

### 3. Git 交付

基线产品 `d3845552`、DevStatus `8deab0a`，车站显示提交 `83b65564`。审计时 PR #133 为 `OPEN`，GitHub CI 47571370148 属于上一基线。`ap-placement-design`、`station-dual-track-ap-layout` 和 `ap-design-station-layout-integration` 已是 `main` 的祖先；工程工作台、工程流程、预览模式、9 号线分支依次为线性后继。主线整合、远端 SHA 和 DevStatus 后续提交以最终交付汇报为准。`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。

## 2026-12-06 主线整合结果

**集成状态：PASS；Phase 5 最终验收状态：PARTIAL。** 本轮按用户指示不处理打印。此处的集成状态只表示指定分支与车站显示代码已进入主线，不表示本机 Full Gate 或真实 Electron 新版聚焦验收通过。

PR [#133](https://github.com/wxj183589/NetConsole/pull/133) 已合并到 `main@5e7b932015c283d8c688d47b171a85e2cd5e607c`，候选头为 `5d6d94f9e9d1e9611a58b31372ebca28cb3257bc`。七个指定分支均已通过 `git merge-base --is-ancestor` 核实为该主线提交的祖先：`ap-placement-design`、`station-dual-track-ap-layout`、`ap-design-station-layout-integration`、`ap-design-engineering-workbench`、`ap-design-engineering-workflow`、`ap-design-preview-mode`、`ap-design-real-line9`。车站聚焦显示提交 `83b65564` 同样位于主线历史中。PR #130 自动标记为合并；已被 #133 完整覆盖的阶段 PR #131、#132 关闭，分支和工作树均保留。

GitHub CI [47613212454](https://github.com/wxj183589/NetConsole/actions/runs/47613212454) 八项全部通过，包括 Python 全量回归、Renderer 测试与构建、Electron 测试与构建、架构契约、主线契约、文档路径检查、基线债务审计和总阻断门。合并提交与 PR 头的代码树 `git diff --stat` 为空。合并后 `main` 上车站预览定向 Renderer 测试为 2 文件、20 项通过，`git diff --check` 通过。没有以此代替真实 Electron 操作验收。

本机 `python -m scripts.check_workspace_layout` 复验仍为 `FAIL`。原五处违规继续存在，且本轮复验发现第六处目录 `D:\study\NetConsole-Workspace\NetConsole-ap-design-engineering-workbench`：它是已登记、干净的 `codex-A/ap-design-engineering-workbench` Git Worktree，创建时间为 2026-12-06 14:03 本地时间，但位于 Workspace 顶层，触发 `UNAPPROVED_WORKSPACE_TOP_LEVEL`、`DUPLICATE_WORKSPACE_REPOSITORY` 和 `WORKTREE_OUTSIDE_CONTAINER`。该目录非本轮创建，未移动或删除。原五处及新增一处均不能隐藏或当作通过。

新版车站聚焦在康泰路、兴元路、塘栖三站及 1920×1080、2560×1440 的真实 Electron 操作和截图仍为 `NOT VERIFIED`。本轮未写入真实开发库、生产数据库或原始 Excel；`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。
