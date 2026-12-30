# 局点与数据存储

Electron `app.getPath('appData')/NetConsole-V2-Operator` 是 V2 的 operator authority，用于桌面控制状态和受控运行目录；它不是业务 DataRoot。业务四库、局点和 Raw 必须位于单独的 `NETCONSOLE_DATA_ROOT` 下。仅在专用测试账户启动，避免接触真实数据。已有目录异常时保留现场，不删除重建，不回退旧库。

[正式四库契约](../architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md)中，`static.sqlite3` 管理资源，`dynamic.sqlite3` 保存动态状态，`tasks.sqlite3` 记录任务，`history.sqlite3` 保存历史事实与索引。`raw/` 保存原始证据。核对 `src/netconsole/backend/v2_product_closed_site_copy.py` 的文件清单。

## V2 Product 存储边界

NetConsole 的正式桌面产品是 Electron Main + Vue + FastAPI/Python Core。局点、数据根、迁移以及 `.ncsite` / `.ncresult` / `.zip` 数据包由 Python Application Service 管理，Electron Main 只提供原生选择器、受控目录打开和 Backend 重启。

当前 V2 Product 的 Electron 配置要求显式、绝对的 `NETCONSOLE_DATA_ROOT`，并将其传给受管 Backend；Electron 的配置实现见 `apps/desktop_electron/src/main/config.ts`，Backend 注入见 `apps/desktop_electron/src/main/backend-manager.ts`。正式业务数据根不是 `appData/NetConsole-V2-Operator`，也不能由当前工作目录、仓库或安装目录推导。自动化测试仅可使用显式的 `<repository-parent>\test-data\NetConsole\<run-id>`。`src/netconsole/core/data_root_configuration.py` 仍保留通用的 Windows HKLM 读取/迁移兼容能力，但当前 Product 构建明确不引用 V1 `build/installer-data-root.nsh`；不能把 HKLM 读取器描述成已接通的 V2 Product 启动入口。NSIS 数据根选择和持久化接线尚未由本环境或 Windows 实机验证，见[数据根](./DATA_ROOT.md)与[构建与发布](../release/BUILD_AND_RELEASE.md)。

Canonical 目录定义见[仓库目录规范](../development/repository-layout.md)，数据根事实和边界见[全局数据根](./DATA_ROOT.md)。

## 文档

- [存储架构](./STORAGE_ARCHITECTURE.md)：全局 authority、producer/consumer/lifecycle owner、数据分类、Site Package 边界与 `UNKNOWN = PROTECT`。
- [数据库设计指南](./DATABASE_DESIGN_GUIDE.md)：current/history/raw/derived 分层、source identity、测量精度、状态去重与查询 parity。
- [数据库与持久化生命周期](./DATABASE_LIFECYCLE.md)：创建、验证、发布、归档、备份、staging、恢复与受控退役。
- [存储测试指南](./STORAGE_TESTING_GUIDE.md)：全局 inventory、Before/After parity、No-Reinflation、Site Package 与只读真实 snapshot 验收。
- [数据根](./DATA_ROOT.md)：默认路径、bootstrap、校验和迁移。
- [局点管理](./SITE_MANAGEMENT.md)：Registry、新建、切换、Legacy/Demo 审计、二阶段回收和活动任务门禁。
- [局点迁移](./SITE_MIGRATION.md)：单局点/全局迁移、staging、回滚边界。
- [局点包格式](./SITE_PACKAGE_FORMAT.md)：未加密完整迁移、脱敏分享、现场采集、采集回传、manifest、checksum、凭据边界和安全合并。
- [备份恢复](./BACKUP_AND_RESTORE.md)：替换导入、旧数据保留和恢复策略。
- [局点数据保留与清理](./SITE_RETENTION.md)：扫描令牌、数据库分类、Online MR 原始数据、任务事件和保护边界。
- [真实数据根验证](./DATA_ROOT_VALIDATION.md)：2026-08-21 Production/Development 历史验证记录；当前 Authority 以[数据根](./DATA_ROOT.md)为准。
- [History Storage V2](./HISTORY_STORAGE_V2.md)：月分片 V2 格式、V1/mixed 兼容、物理基线和真实 snapshot/query 结果。
- [数据布局](./DATA_LAYOUT.md)：Legacy external HistoryStore 已退役；Current/Recent10 与 Task Center operational task rows 的当前边界。
- [安全边界](./SECURITY.md)：路径、ZIP、API 和 Electron IPC 约束。
- [现场诊断包能力](./FIELD_DIAGNOSTIC_CAPABILITY.md)：现有健康指标复用与新增只读采集。
- [现场诊断包设计](./FIELD_DIAGNOSTIC_DESIGN.md)：Worker、脱敏、限额和完整性契约。
- [现场诊断包使用](./FIELD_DIAGNOSTIC_USAGE.md)：现场人员操作步骤。
- [现场诊断包测试报告](./FIELD_DIAGNOSTIC_TEST_REPORT.md)：自动化覆盖与现场验证边界。

机器可读的 owner、authority、分类、package/backup/migration policy 位于
[`config/storage_registry.yaml`](../../config/storage_registry.yaml)。注册表用于架构门和生命周期
约束，不等于生产迁移、删除、Server HDD 观察或 No-Reinflation 全部验收已经完成；未知 owner/authority
统一按 `UNKNOWN_PROTECT` 处理。对应架构决策见
[Storage Authority And Lifecycle ADR](../architecture/ADR-storage-authority-and-lifecycle.md)。

旧存储维护能力仍有 `/api/v1/sites` 和 `/api/v1/storage/data-root` 消费者，但它们不是 V2 Product 的整数业务入口。V2 Product 的局点/四库健康消费者使用 `/api/v2/integer/catalog/site-storage/health`，设备、任务和历史页面使用对应的 `/api/v2/integer/*` 原生接口；不得用旧 `/api/v1` 页面或服务作为 Product 接管证据。旧维护接口的局点回收、保留清理和 Task Center 复用规则仅适用于仍注册的兼容/维护消费者，不能据此建立第二套 Product 任务模型。
