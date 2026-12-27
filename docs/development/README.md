# 开发文档

## 用途与边界

本目录维护跨领域工程规则；根 [AGENTS.md](../../AGENTS.md) 是 Codex 与仓库操作约束，[开发规则](../DEVELOPMENT_RULES.md) 是当前工程规则入口。生产代码、测试与机器可读 Registry 优先于说明文档。

V2 四库、整数身份、Owner/Scheduler、Raw/Facts/Current/History、Electron 运行和剩余代码耦合以[当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)为准。本目录中的 dated report、SQL 记录和迁移证据不能作为 V2 新开发入口。

`V1-Data-Preservation-Plan.md`、`V1-Retirement-Roadmap.md`、`V1-V2-Feature-Mapping.md` 和 `V2-Takeover-Gaps.md` 是退役治理/缺口记录；它们不授权旧路径、旧数据库或规划功能作为当前实现。

## 主要入口

- [Change Impact Framework](./CHANGE_IMPACT_FRAMEWORK.md)：L1-L4、共享契约、消费者和合并后验证。
- [API / Application 边界](./API_APPLICATION_BOUNDARY.md)：FastAPI Router、Service、Repository 与传输职责。
- [仓库目录规范](./repository-layout.md)：源码、测试、脚本、运行数据和构建产物归位。
- [Workspace 目录规范](./workspace-layout.md)：Workspace 顶层、Worktree、测试数据、构建报告和只读自动检查的唯一权威规则。
- [Tray 局点同步历史契约](../archive/TRAY_SITE_SYNC_CONTRACT_2026.md)：旧 `/api/v1/sites` Tray 行为证据；不是 V2 四库/整数身份开发入口。
- [本地验证与 Gate](./SELF_HOSTED_CI.md)：GitHub Actions 退役后的本地主机/副机验证边界。
- [Codex Skills](./CODEX_SKILLS.md)：项目 Skill 路由和维护规则。

## SQL 读取优化记录

- 第一阶段：[SQL 查询审计](./SQL_QUERY_AUDIT_20261117.md)、[共享读取优化报告](./SQL_QUERY_OPTIMIZATION_REPORT_20261117.md)、[定向验证](./SQL_QUERY_VALIDATION_20261117.md)。
- 第二阶段：[专项审计](../investigations/sql-phase2-20261117/SQL_PHASE2_AUDIT_20261117.md)、[优化报告](../investigations/sql-phase2-20261117/SQL_PHASE2_OPTIMIZATION_REPORT_20261117.md)、[定向验证](../investigations/sql-phase2-20261117/SQL_PHASE2_VALIDATION_20261117.md)、[性能对比](../investigations/sql-phase2-20261117/SQL_PHASE2_PERFORMANCE_COMPARISON_20261117.json)、[查询计划](../investigations/sql-phase2-20261117/SQL_PHASE2_QUERY_PLAN_20261117.json)、[剩余问题](../investigations/sql-phase2-20261117/SQL_PHASE2_REMAINING_ISSUES_20261117.md)。

## 依赖关系

工程规则由代码、测试、构建脚本、机器可读 Registry 和项目 Skills 消费；文档不得创建与 Guard 冲突的例外。

## 数据与状态

本目录只保存版本化规则，不保存运行数据库、日志、设备回显、凭据或生成报告。

## 测试与修改

修改规则时同步相关 Guard、测试、Skills 和索引，并运行 Markdown 链接检查与直接消费者回归。

## 生成与清理

一次性 Audit、Assessment、Plan、Investigation 和已完成迁移波次不进入本目录；仍有价值的长期规则应并入以上 SSOT，必要历史证据进入受控归档。

## 相关文档

参见 [文档索引](../README.md)、[测试基线](../testing/BASELINE.md)和[当前架构](../ARCHITECTURE.md)。
