# NetConsole V2 文档退役与统一报告

## 1. 审计范围和基线

- 仓库：`wxj183589/NetConsole`
- 基线分支：`nc-v2`
- 开始审计时读取的 `nc-v2` SHA：`804273a81b4b367130b2131b3ddb7f9e22c98e1c`
- 交付前远端最新 `nc-v2` SHA：`a9d33cfcc8be1f9c65230b7ce406b3c040973e4f`；任务提交已 rebase 到该基线。
- 任务分支：`codex-web/docs-v2-retirement-20261228`
- 审计范围：递归检查 `docs/` 下 Markdown、JSON 和其他文档资产；开始审计时为 **1789** 个文件，远端基线前进后新增 4 个 V1/V2 接管记录，最终审计基线共 **1793** 个文件。
- 代码反向核对：Electron product entry、V2 persistent catalog、四库整数仓储、collection engine/scheduler、V2 domain runtimes、feature registry、Electron package/build scripts 和相关测试。

本报告是本轮审计证据，不替代开发人员日常阅读的规范。当前开发、测试、运行和发布应从 [V2 当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md) 进入。

## 2. 处理结果和分类

| 分类 | 本轮处理 |
| --- | --- |
| A. 当前 V2 正式规范 | 统一到 `docs/README.md`、`docs/ARCHITECTURE.md`、`docs/DEVELOPMENT_RULES.md`、`architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md`、`storage/README.md`、`testing/BASELINE.md`、`release/BUILD_AND_RELEASE.md` 及领域入口；这些入口均声明代码/Registry/测试优先 |
| B. V2 已实现但原文档缺失 | 新增当前生产运行模型，补齐四库、整数身份、Owner/Scheduler、Raw/Facts/Current/History、设备能力矩阵、历史回放/导出、Electron 运行和轻量包边界 |
| C. V1/重复内容无独立价值 | 删除 4 个完全重复的归档副本；旧 `/api/v1` Tray 运行契约不再作为开发入口 |
| D. 仍有审计价值的历史资料 | 保留 `archive/`、`investigations/`、`research/`、阶段报告和生产故障/迁移证据；将 Tray 契约移至 `docs/archive/TRAY_SITE_SYNC_CONTRACT_2026.md` |
| E. 阶段性研发记录 | `autonomous-development/`、`phase582/`、`phase584/`、`phase585/`、`phase587/`、`phase588/`、dated reports 和 Phase 4/5 资料保留，但索引明确标为历史证据，不再作为现行规范 |
| F. 重复文档 | 合并 3 组完全相同文件：Trackside AP 完成报告、Trackside AP 持久化报告、历史交付 reconciliation；保留单一副本并修复索引 |

本轮没有为了减少数量删除有独立故障分析、迁移证据或真实设备边界的历史文件。

## 3. V2 规范统一内容

### 3.1 架构和存储

- 正式产品链固定为 Electron Main/Preload → Vue Renderer → FastAPI/Python Core → Application/Domain → Repository/Runtime。
- 每个整数 `site_id` 使用 `static.sqlite3`、`dynamic.sqlite3`、`tasks.sqlite3`、`history.sqlite3` 四库；Raw/Facts/Derived/Archive 分层。
- 资源使用正的 SQLite 64 位整数和 `SourceDeviceKey(source_id, generation_id, local_device_id)`；名称、IP、MAC、旧 UUID 不能猜测或合并 V2 资产。
- V2 产品 operator authority 是 Electron `appData/NetConsole-V2-Operator`；首次运行使用用户选择的父目录和 `netconsoledata-v2`；测试使用隔离根。

### 3.2 采集和领域能力

- 新采集统一由 Collection Engine、Owner 和 CollectionScheduler admission 管理，具备有界并发、队列、Raw 预算、精确资源 key、取消/恢复/关闭证明。
- AC、FIT-AP、交换机 LLDP/端口、轨旁 AP、MESH/MR、Syslog、Quick Ping、Heartbeat、配置快照和 MR Raw/离线解析均登记在 V2 能力矩阵中；具体型号和现场可用性仍服从 Feature Registry 与真实设备证据。
- 车辆质量文档改为“车辆/MR 探测事实的历史报告/导出”，不再把当前 facts report 表述成未经代码支持的评分模型。
- History 负责确认事实和索引，Raw 保持原始证据；回放、分页、导出必须保留来源、时间和完整性语义。
- 轻量包仅通过受控 Static/Raw/Facts/History receipt、校验和合并；复杂双向历史同步不被文档承诺为当前能力。

### 3.3 开发、测试和发布

- V2 原生开发使用 `pnpm --dir apps/desktop_electron run dev:v2-product`；V2 构建和 dual/portable/nsis 打包命令见当前生产运行模型和 `release/BUILD_AND_RELEASE.md`。
- 旧 Qt、Go Agent、旧 `/api/v1`、旧 `tasks.db`、HKLM 数据根和旧 LocalAppData 目录被标记为历史/兼容边界，不能作为新功能或 V2 操作步骤。
- 测试只使用隔离根；自动化、Electron 人工、真实设备/局点和正式制品是独立证据维度，`PARTIAL`/`IMPLEMENTED_UNVERIFIED`/`REAL_DEVICE_PENDING` 不得提升为 COMPLETE。
- 阶段报告仍可说明为什么某项未完成，但不再定义当前 API、路径、任务模型或运行入口。

## 4. V1 现行规范退役情况

已从活动导航和开发入口中退役：

- 旧 Qt/Browser/Go Agent 产品形态；Agent 仅作旧数据字段兼容读取。
- 旧 UUID、旧单库/旧 `tasks.db`、HKLM `DataRoot`、`D:\NetConsoleData`/`LocalAppData` 默认路径。
- 旧 `/api/v1` 作为 V2 新功能示例；当前原生 catalog 以 `/api/v2/integer/...` 为准。
- 旧 Tray `/api/v1/sites` 操作契约，已移入归档。
- V1 安装、迁移、无人值守、采集包同步和远端 Agent 操作流程，已在当前入口标注为退役/兼容证据。

未删除的旧源码耦合单独记录，不应被文档遮盖：`entry.ts` 仍保留 legacy 分派；部分 legacy router/service 和旧任务/站点路径仍有源码消费者；Electron 基础 `package.json` 仍有旧 productName/appId/installer include，V2 package script 在构建阶段生成 V2 配置；开发脚本仍有旧 `D:\NetConsoleData` 的保护/验证分支。这些都属于后续代码收口或验收任务，本轮没有修改生产代码。

## 5. 统计

统计口径是“基线 `nc-v2` 的递归 docs 文件”与“本分支最终文件”；合并指完全重复组，不把普通交叉引用算作合并。

1. 审计文档总数：**1793**（含交付前远端基线新增的 4 个接管记录）。
2. 保留的原有文档：**1789**（最新基线文件减去 4 个重复副本）。
3. 修改文档数量：**30 个既有文档**（含项目根 `README.md` 的导航更新；其中 29 个位于 `docs/`）。
4. 合并文档数量：**3 组**。
5. 归档文档数量：**1 个**（Tray 兼容契约从 `development/` 移入 `archive/`；其余历史资料原已在归档/调查/研究目录）。
6. 删除文档数量：**4 个**，均为经 SHA-256 证明完全重复的副本。
7. 失效链接修复数量：**2 个路径引用**（Tray 文件移动后的引用）；删除前后执行全量相对链接扫描，最终不得有指向不存在文件的 Markdown 相对链接。

最终文件数为：`1793 - 4 + 2 = 1791`。其中新增 2 个文件是当前生产运行模型和本报告。

## 6. 定向验证

交付前在任务分支执行并记录以下结果：

- `git diff --check`
- Markdown 相对链接扫描，规则与 `tests/test_project_docs_layout.py::test_markdown_relative_links_exist` 相同
- 文档目录文件数与 `git diff --name-status` 复核
- 旧路径/API/命令扫描：`/api/v1`、`tasks.db`、HKLM、旧 `D:\NetConsoleData`、`LocalAppData`、旧 Agent 入口；只允许历史/兼容上下文出现
- `git diff --name-only -- ':(exclude)docs/**'` 只允许项目根 `README.md` 的文档导航更新，不得出现生产代码、测试、scripts 或 Skills
- 不执行全量业务测试，不修改生产测试断言、scripts 或 Skills 实现

pytest 在当前 Cloud 环境不可用时，使用 Python 标准库复现仓库的 Markdown 链接解析规则；这不改变检查口径。

## 7. 交接状态

- Commit SHA：待最终提交后填写。
- 远端 Push：待提交后核对任务分支 SHA。
- PR：待推送后创建，目标为最新 `nc-v2`，不直接合入 `main` 或 `nc-v2`。
- 验收人：ROG 本地 Codex；由其结合 A–F 研发状态选择性合入。

剩余风险是生产代码仍保留部分 V1 兼容路径、V2 包配置的旧兼容字段、真实设备/Windows 安装升级证据尚未全部完成，以及文档审计不能替代业务实现验收。本轮不扩大到这些代码或测试修改。
