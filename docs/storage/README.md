# 局点与数据存储

V2 源码与安装包均使用 Electron `app.getPath('appData')` 下的 `NetConsole-V2-Operator`。仅在专用测试账户启动，避免接触真实数据。已有目录异常时保留现场，不删除重建，不回退旧库。

[正式四库契约](../architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md)中，`static.sqlite3` 管理资源，`dynamic.sqlite3` 保存动态状态，`tasks.sqlite3` 记录任务，`history.sqlite3` 保存历史事实与索引。`raw/` 保存原始证据。核对 `src/netconsole/backend/v2_product_closed_site_copy.py` 的文件清单。

## 历史存储组件（仅供审计，不是 V2 操作流程）

NetConsole 的正式桌面产品是 Electron Main + Vue + FastAPI/Python Core。局点、数据根、迁移以及 `.ncsite` / `.ncresult` / `.zip` 数据包由 Python Application Service 管理，Electron Main 只提供原生选择器、受控目录打开和 Backend 重启。

以下 `HKLM\Software\NetConsole\DataRoot`、`D:\NetConsoleData`、`D:\NetConsoleData-dev`、`sites/`、`agents/` 和旧单库布局是 V1/迁移证据。它们不能作为 V2 的启动命令、默认路径、测试路径或新功能设计依据；需要追溯旧数据时只读使用，并保留 manifest、哈希和完整性结果。

V2 的当前路径和四库规则见[当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)。产品 operator authority 是 Electron `appData/NetConsole-V2-Operator`；首次运行由用户选择父目录并创建 `netconsoledata-v2`；自动化使用隔离测试根。当前实现不以 HKLM 指针、旧 LocalAppData 目录或仓库目录作为 V2 默认数据根。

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
- [数据布局](./DATA_LAYOUT.md)：V1 历史单库/数据根布局取证；V2 当前边界以本文和生产运行模型为准。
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

V2 原生 catalog 使用 `/api/v2/integer/...` 路由和四库 Repository。文档中的 `/api/v1/sites`、`/api/v1/storage/data-root`、旧 `tasks.db` 和旧 retention handler 只表示源码中的兼容/迁移消费者，不得作为 V2 API 示例。V2 的删除、导入、保留和清理操作仍必须由受控 Application Service、令牌、审计和事务完成，未知数据按 `UNKNOWN = PROTECT` 处理。
