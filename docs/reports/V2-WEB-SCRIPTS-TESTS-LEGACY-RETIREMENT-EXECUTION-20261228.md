# NetConsole V2 Legacy 运行链退役与独立产品化执行报告

## 1. 基线与边界

- 仓库：`wxj183589/NetConsole`
- 执行分支：`audit/v2-web-scripts-tests-cleanup-20261228`
- 本轮开始时审计分支：`8c298f9236a129a4f9e13104b0dcea7a3694d945`
- 本轮开始时 `origin/nc-v2`：`927f13d6de88efbf246470c3c9fdaa2fda7214c6`
- 本轮清理提交：`5f40ee5c4792d3cec5a23ef4aff65bde442e43a5`
- 远端回读：`origin/audit/v2-web-scripts-tests-cleanup-20261228` 与清理提交一致。
- 交付时 `origin/nc-v2` 回读：`025c498ba15c553468d16d60d624eaffff097925`；该分支在本轮执行期间由其它活动线路前进，本轮没有向 `nc-v2` 推送或写入。

本轮只操作独立审计分支。没有修改 `nc-v2`、`main`、其它工作树、`.venv`、`node_modules`、数据库、用户数据、原始日志或 MR/MESH 原始资产；没有执行 `git clean`、`git reset`、stash 或强制推送。

## 2. 实际清理结果

### 已删除的无效脚本

| 数量 | 路径 | 证据 | 处理 |
|---:|---|---|---|
| 1 | `scripts/build/release.py` | `release()` 永久抛出 `ReleaseAutomationDisabled`；无 CI、package 或正式发布调用者；唯一生产引用只是 `clean_build_spec.py` 借用 `render_version_info` | 删除停用的旧 Git 发布 CLI |

为避免影响 PyInstaller，原 PE 版本资源函数迁移到 `scripts/build/version_info.py`，并将 `clean_build_spec.py` 的导入改为新 helper。构建输出格式保持不变；迁移不是新增发布入口。

### Tests 与依赖

- 本轮删除测试：0 个。删除的三组测试只验证已删除的停用 CLI；版本资源校验迁移到 `version_info` helper。
- 本轮删除依赖：0 个。`package.json`、`pyproject.toml` 和锁文件中的依赖均仍有当前 V2 构建、Electron、Renderer、Python 服务或测试消费者；没有证据支持删除。
- 本轮未删除 `package:full`、`build-edition-installer.mjs`、`electron_runtime.py`、`api/main.py` 或历史转换工具：它们仍有 Windows 发布链、TEST/sidecar、历史读取或迁移消费者。

## 3. V2 正式运行链依赖矩阵

| 能力 | 代码证据 | 自动化证据 | Windows 实机 |
|---|---|---|---|
| Electron 默认启动 | `entry.ts` 无参数分派到 `v2-product-entry.ts`；Product child 使用 `--v2-product-child` | 第三轮 launcher/packaging 契约已通过；本轮 packaging `29/29` | 未执行，PENDING |
| Backend 启动 | `persistent-catalog-launch.mjs` 仅为 product 选择 `netconsole.backend.v2_persistent_product_child`；冻结入口拒绝任意参数、TEST storage 和开发真实数据 | 本轮做了源引用检查；没有 `.venv`/冻结 Backend，未伪报进程启动通过 | 未执行，PENDING |
| V2 四库初始化 | `v2_persistent_catalog_child.py` 直接调用 `open_v2_persistent_catalog`；`v2_persistent_catalog.py` 明确 `no legacy fallback` | Python pytest 未运行：环境无 pytest | 未执行，PENDING |
| 正式采集引擎 | Product child 进入 `serve_from_parent`，Catalog 使用 `v2_persistent_collection_admission` 与 V2 native collection routes | 代码路径核对通过；无真实设备/生产数据 | 未执行，PENDING |
| Scheduler | `CollectionScheduler` 固定 worker、`max_active=2`、`max_queue=128`、raw budget `64 MiB`，每设备单活动任务 | 代码证据通过；未运行长稳/真实设备 | 未执行，PENDING |
| History / Raw | V2 persistent Catalog imports trusted history/raw readers；child 使用固定 renderer/backend layout | Node contract 基线保留；Python integration 未运行 | 未执行，PENDING |
| Windows Portable | V2 generated package 使用 `com.loveok.netconsole.v2`、`NetConsoleV2` 和 `--target portable` | packaging contract 通过；Linux 不生成 Windows 制品 | 未执行，PENDING |
| Windows NSIS | V2 generated profile 使用 per-user NSIS，不引用 V1 HKLM `DataRoot` include | packaging contract 通过；真实 NSIS 未执行 | 未执行，PENDING |
| 安装/升级 | V2 product identity 与独立 operator authority 在 `build.mjs`/product runtime 中生成；升级恢复能力仍保留 | 只完成源码/契约检查 | 未执行，PENDING |

结论：V2 默认正式链已独立于 Legacy runtime；“代码中仍存在旧实现”不等于它进入默认 Product child。通用 `electron_runtime.py` 仅由显式 TEST、repository replay、synthetic syslog 和开发 sidecar 使用，不能在本轮删除。

## 4. Legacy 保留项与未退役项

### 必须保留

- V1 历史数据库读取、CSV/工作簿转换、UUID 到 V2 整数 ID 映射。
- WMESH/MR 原始日志解析、协议规则、历史回放、Raw 证据和迁移/恢复工具。
- `LegacyMeshV1ApplicationService` 及 `/mesh-analysis/legacy-v1` 相关能力：它仍被通用 API router 和历史回归使用；V2 Product child 不导入通用 `create_app()`。
- `electron_runtime.py`：被 Electron TEST、repository replay、synthetic syslog 和 Python/Electron 定向测试直接引用。
- `package:full` 与 `build-edition-installer.mjs`：仍被 `package_windows.ps1`、Python installer 和安装器契约测试引用。它们是显式兼容/Windows 发布链，不是默认 `package`、`package:dir`、`package:portable` 或 `smoke:package` 的调用者。

### 本轮未处理的 REVIEW/B 项

1. `package:full` 旧 Windows installer 编排仍使用根 `package.json` 的旧打包配置；迁移前删除会破坏 `package_windows.ps1` 和发布清单。需要 ROG 先在 Windows 完成等价 V2 installer 链验证。
2. `apps/desktop_electron/src/main/index.ts` 与通用 `create_app()` 仍服务 TEST/sidecar/历史接口；不能按文件名删除。
3. 历史 `scripts/storage`、`scripts/maintenance`、`scripts/dev` 工具继续保留；它们有测试、架构注册、文档或数据转换消费者。

## 5. 性能与资源审计

### 已核实的保护

- V2 collection scheduler 使用固定 worker 和有界等待队列，不是无界线程池。
- Syslog V2 ingress 使用有界 UDP/parser queue；运行时按 `queue_capacity` 重建有界队列。
- Local traffic adapter 使用 `queue.Queue(maxsize=256..4096)`，并由 stop event 和线程生命周期管理退出。
- Catalog child 的 uvicorn listener 使用 `limit_concurrency=16`、keep-alive 3 秒、graceful shutdown 5 秒；Electron child shutdown 使用关闭事件证明，不以强杀伪造成功。
- 受影响的 SQLite 读取路径使用显式 close/closing；本轮没有发现可以在不触及核心业务的情况下安全修复的确定性泄漏。

### 仍需专项验证的风险

- `mesh_analysis_query_service.py` 存在对单个 Raw 内容的整段读取；大文件/恶意上传的峰值内存需要 Windows 长稳和大文件专测。
- 设备归档导出在服务层有记录数量上限，但 XLSX/CSV 组装仍可能形成瞬时内存峰值；需要产品数据规模基准。
- 通用旧 `create_app()` 仍实例化较多 Legacy/general service；它不进入 Product child，但 TEST/sidecar 的启动成本和资源回收需分别验证。
- 未执行真实 Windows 安装、升级、卸载、Backend 冻结 smoke、Electron GUI 长稳或设备采集，不能将这些项目报告为通过。

## 6. 本轮定向验证

| 检查 | 结果 |
|---|---|
| `version_info.render_version_info('v1.0.7')` 版本资源契约 | PASS |
| 受影响 Python 文件 AST 解析 | PASS |
| Electron `tests/packaging.test.ts` | 1 file / 29 tests PASS |
| 源码引用检查 | PASS；生产源码不再引用 `scripts.build.release`、`ReleaseAutomationDisabled` 或删除路径 |
| `git diff --check` | PASS |
| Python `pytest` | 未执行；当前隔离环境没有 pytest 模块 |
| 第三轮 Node contract 基线 | 171 项：153 passed、14 项 Linux 环境受限失败、4 项 Windows-only skip；未把受限结果伪报通过 |
| 第三轮 Electron 全量基线 | 433 passed、33 环境/平台受限失败、5 skipped；Linux Go helper/Windows 能力限制仍需 Windows 复验 |

## 7. Git 交付与 ROG 后续任务

- 分支：`audit/v2-web-scripts-tests-cleanup-20261228`
- 清理提交：`5f40ee5c4792d3cec5a23ef4aff65bde442e43a5`
- 报告提交：本报告所在提交
- `origin/nc-v2`：起始基线为 `927f13d6de88efbf246470c3c9fdaa2fda7214c6`，交付回读为 `025c498ba15c553468d16d60d624eaffff097925`；本轮未修改该分支。
- 未合并新的 `nc-v2` 提交，未修改正式主线。

需要 ROG 本地/Windows 处理：

1. 将 `package:full`/Python installer 迁移到 V2 独立 appId、per-user NSIS、Portable/NSIS 双目标后，再评估删除旧 Full 包装链。
2. 在 Windows runner 执行 26 个 Node tests、V2 package dual、package smoke、冻结 Backend smoke、安装/升级/卸载和 GUI 长稳；记录真实 PASS/FAIL/PENDING。
3. 如要继续移除通用 `electron_runtime`、`api/main.py` 或 Legacy Mesh service，必须先提供 TEST/sidecar/历史接口的替代入口和完整回归证据。
