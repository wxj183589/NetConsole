# NetConsole 1.5.23 第四轮安全审计与发布候选验收

日期 2026-12-08。产品基线 `7a66fc0f`，DevStatus 基线 `c3490dd`。沿用 Draft PR #136。当前结论 **PARTIAL，暂缓生成发布候选**。

| 范围 | 结论 | 证据及未闭合条件 |
| --- | --- | --- |
| 核心迁移 | PASS（隔离回归） | 新建、增量合并、冲突、重复导入、历史 Excel 和图纸哈希通过 Python 套件。真实 Electron 验证项单独列出 |
| 事务恢复 | PASS（进程级矩阵） | 复跑十个进程终止点，新增恢复删除附件期间再退出及连续两次启动 |
| 迁移包安全 | PARTIAL | 当前格式的新增预检及回归通过。原格式含明文风险，历史九局点完整同源恢复与兼容性矩阵仍缺证据 |
| 数据对账 | PASS（合成样本） | 隔离两局点逐表及文件哈希。原始九局点完整同源新包对账为 PARTIAL |
| 原始资料 | PASS（文件身份） | 样本已找到。原生成进程和精确构建标识不可从历史 Manifest 还原 |
| 1920×1080 原生显示 | BLOCKED | Windows 显示模式测试返回 -5 |
| 发布候选 | 暂缓 | 完成历史投影拒绝归因、同源完整包对账及剩余实机验收后复核 |

## 事务状态与恢复

沿用第三轮机制。预检和提取在隔离暂存中完成。增量提交时用持久化日志记录目标附件及哈希，先发布新增附件，在数据库事务中写入迁移提交标记。附件发布到 SQLite 提交之间存在短暂窗口。启动恢复以 DB 提交标记决定核对已落盘附件，或按日志和哈希回滚本次新增附件。恢复清理只处理当前迁移日志中的新增路径。原有同路径内容在提交前做冲突检查。WAL 快照与恢复覆盖现有数据库路径，未引入手动删除 WAL 或 SHM 的操作。

在既有局点注入第二次进程退出，位置为恢复已移除正式图纸、尚未清理持久化日志。再次启动完成清理，随后再启动零次恢复。测试同时检查 `integrity_check`、外键、原业务节点、附件 SHA-256 及重导。第三轮 Electron 强杀及重启证据仍保留。

## 当前格式安全

`site_storage.py` 检查 ZIP 路径和成员数、大小写重复、文件目录前缀冲突、保留名、控制字符、长路径、符号链接、单文件及总展开大小，以及高压缩率。Manifest 增加重复键、体积和身份字段校验。继续校验包级成员和 SHA-256、局点标识、版本化附件引用及文件清单，拒绝重复附件路径。提取时重新核对 SHA-256。XLSX 原件与生成文件都在预检检查 ZIP 结构、CRC、OOXML 元数据、宏标记及解压边界。原始 Excel 不经重新保存。

声明为缺失或外部的引用继续按已存在的迁移契约报告。对账中单独记录引用状态。SHA-256 验证包内一致性，发布评估仍依赖可信来源和业务核对。

## 原始九局点样本

用户提供的 `C:/Users/18358/Desktop/NetConsole_多局点轻量包_20261207.zip` 共 207,159,716 字节。SHA-256 为 `be88202202bb6a15955c9040214c931e81dd0c92d2f6aa5e6e7836e94a041fbe`。只读检查通过 CRC，外层格式 1，内含九个格式 4 包，均记录 Backend 1.5.21。原包可能含敏感资料。九个内包均声明包含凭据，外层声明 WPS 明文并含九个 WPS 成员。已知凭据列的非空值计数为 2,109，含用户名，审计证据不保存字段值。

`git show ab8c9c2e:src/netconsole/services/site_storage.py` 可核对 1.5.21 实现使用运行中 Backend 的 `APP_VERSION` 写内包版本，且支持整库及明文 WPS 导出。原样本未记录具体进程、EXE 路径或构建标识。内嵌 SQLite 合计 1,802,293,248 字节。六个历史库的离线投影被校验拒绝，另三个完成数据库投影。SQLite 缺少 `dbstat`，无逐表/索引字节数。离线投影尺寸仅用于排查，不能用于报告完整新包的节省比例。

## 数据对账

见 [机器可读结果](MULTI_SITE_LIGHTWEIGHT_ROUND4_RECONCILIATION.json)。合成隔离样本按局点记录源库、迁移库与恢复库逐表计数，核心节点、设备、设计点位等计数一致。全库总行数分别为 37 / 25 / 41 和 29 / 17 / 30。恢复库会初始化局点运行表和元数据，采集历史按域排除。生成轨旁 AP 工作簿按重新生成归类，逐包对照恢复字节。历史原件及图纸核对源文件、包成员和恢复文件 SHA-256。两局点均通过 SQLite 完整性及外键检查，重复导入的各表记录数保持一致。合成样本无外部引用，不覆盖历史样本兼容性。

## 软件说明与维护

导航顺序为日志与维护、正式包环境自检、局点与数据管理、系统设置。新路由为 `/runtime-self-check` 和 `/storage-management`。两页复用 `module.system_settings` 权限和原 Backend 入口，保留独立工作区标签。已有标签恢复时保留新页面的显式直达路由。旧 `/settings?section=site-storage` 跳转到局点管理。局点切换、导入导出和终端参考配置仍由现有面板、Store 和服务处理。

真实源码 Electron 使用隔离数据根。独立自检页返回 REST 中文往返正常，局点管理旧入口跳转及刷新通过，原生文件对话框完成选择并进入预检。已核实基础包恢复后的局点可切换，增量导入任务达到 COMPLETED，图纸冲突在预检拦截，终端参考字号可从 14 应用为 21 并恢复到 14。初次路由截图外尺寸为 1296×808，重测截图使用 2560×1392 最大化窗口，两组实际显示模式均为 2560×1440。第三轮 2560×1440 显示器及 1920×1080 窗口证据保留原口径。第四轮原生 1920×1080 被 Windows 拒绝，显示验收保留阻断。

## 测试与证据

- Python 迁移、API、终端和 Feature 注册测试使用 `pytest -q tests/test_site_storage.py tests/test_site_storage_api.py tests/test_terminal_api.py tests/test_terminal_workspace.py tests/test_terminal_settings.py tests/test_integrated_site_package_validation.py tests/test_feature_registry_groups.py --tb=short`，211 通过、1 跳过。
- Renderer 全量 255 个文件、1,853 项通过。运行 `pnpm test`。类型检查 `pnpm exec vue-tsc --noEmit` 与 `pnpm build` 均通过。
- Electron 定向 15 项通过。运行 `pnpm test tests/workspace-validation.test.ts tests/workspace-window-controller.test.ts` 和 `pnpm typecheck`。系统设置 API 及设置存储定向 `pytest -q tests/test_system_settings_web_api.py tests/test_settings_store_safety.py` 20 项通过。
- Python 修改文件执行 Ruff 和 `py_compile`。Workspace 布局和 Git 差异已核对。
- [证据索引](MULTI_SITE_LIGHTWEIGHT_ROUND4_EVIDENCE.json) 记录 Workspace 中的日志、原包安全摘要及截图。调整前截图取自第三轮。

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。长期开发数据写入为 0。
