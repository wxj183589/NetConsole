# NetConsole 第 7.1/8 阶段历史 Bug 与关键不变量矩阵

日期：2026-12-16
范围：NetConsole 旧版 NC；只使用隔离测试数据和现有代码测试夹具。
结论：自动化回归通过的项目记为 `PASS`，不把 Electron GUI、Excel/WPS 原生操作或真实设备现场操作写成已验收。

## 历史 Bug 矩阵

| 项目 | 关键入口/不变量 | 自动化证据 | 状态 | 未覆盖边界 |
| --- | --- | --- | --- | --- |
| PR #114 Quick Ping 时间桶 | 统一将带时区时间归一到 UTC；自然秒桶半开区间；重复样本不重复计数；跨日和 DST 不改变时间顺序 | `tests/test_ground_unattended_ping_business.py`、`tests/test_ground_unattended_quick_ping.py`，纳入组合回归 | PASS | 不代表跨 Windows 主机区域设置的 GUI 验收 |
| PR #116 Syslog JOIN 状态隔离 | Syslog 自己维护 JOIN/位置状态；连接失败、取消和重试不能借用其他采集流状态 | `tests/test_ground_unattended_syslog_manual_join.py`、`tests/test_ground_unattended_syslog_field_validation.py`、`tests/test_ground_unattended_syslog_v2_stress.py` | PASS | 未连接真实 AC/交换机 |
| PR #124 Raw Registry 竞态 | durable commit、Registry 可见性和 offset/checkpoint 顺序一致；缺口不能被 offset 越过 | `tests/test_udp_syslog_reliable_spool.py`、`tests/test_ground_unattended_raw_lifecycle.py`、`tests/test_raw_registry_migration.py`、`tests/test_audit_raw_registry_reconciliation.py`；本阶段 Raw 组合 88 项通过 | PASS | 未在 Production/Dev Authority 注入故障 |
| PR #133 AP 设计预览 | 预览失败保持明确错误；历史几何、项目隔离和断链来源不伪造；HTTP 回退不等于 GUI 成功 | AP 设计/历史几何/工程预览/工作簿/仓储定向回归 65 项通过；`RailApDesignView.test.ts` 20 项通过 | PASS（自动化） | Electron 实际窗口、200 HTML 回退现场和真实数据 GUI 为 NOT VERIFIED |
| PR #143 双侧光衰导出 | AP 侧 Rx、交换机侧 Rx、时间和状态保持独立；缺失不互填；主表/异常表保持模板契约 | `tests/test_ap_optical_treatment_event_history.py`、`tests/test_trackside_ap_business_export_web.py` 等组合回归通过 | PASS（接口/文件逻辑） | Excel/WPS 原生打开、保存、重开和真实工作簿仍 NOT VERIFIED |

## 关键不变量回归

| 不变量 | 证据 | 状态 |
| --- | --- | --- |
| 原始文件在归档 ZIP 校验、Registry 登记和恢复边界完成前不能清理 | Raw lifecycle、archive、reliable spool 组合测试覆盖 CLOSED、RAW_DELETE_PENDING、RAW_PURGED、归档重试和恢复 | PASS |
| `RAW_PURGED` 只表示有效归档已接管原始读取职责，不表示证据消失 | 归档读取、Registry 重建和原始文件清理定向测试 | PASS |
| 任务取消只产生一个终态，已完成设备结果不被回滚 | Job Center、Syslog/采集任务取消和重试定向测试 | PASS |
| AP 设计草稿不进入正式统计；基线必须显式确认 | AP 仓储 17 项、AP 设计组合 65 项；旧 schema 缺少基线表时仍保持待确认，本阶段新增显式基线确认测试 | PASS |
| Revision/幂等重放不能重复发布、重复关联或覆盖历史人工关系 | AP 发布/关联仓储测试、Syslog raw checkpoint 和导出一致性测试 | PASS |
| 任务终态不能被迟到事件覆盖 | `tests/test_job_center.py` 对当前 7 个状态和 7 个目标状态做有限遍历；终态仅允许同状态，迟到 `finished` 事件被拒绝；Task Center 组合 71 项通过 | PASS（有限模型） |
| 局点、项目、身份和权限边界不串域 | 隔离/身份组合 220 项通过；权限、路径和任务安全组合 466 项通过；均使用隔离 fixture | PASS |
| 时间边界、排序、分页和重复请求保持稳定 | Quick Ping、历史查询、导出、AP 发布/导入、WPS 快照组合 346 项通过 | PASS |

## 本批执行证据

```text
tests/test_ground_unattended_ping_business.py
tests/test_ground_unattended_quick_ping.py
tests/test_udp_syslog_reliable_spool.py
tests/test_audit_raw_registry_reconciliation.py
tests/test_raw_registry_migration.py
tests/test_ap_optical_treatment_event_history.py
tests/test_trackside_ap_business_export_web.py
=> 106 passed, 2 warnings

tests/test_ground_unattended_raw_lifecycle.py
tests/test_ground_unattended_archive.py
tests/test_ground_unattended_history_query.py
tests/test_ground_unattended_syslog_field_validation.py
tests/test_ground_unattended_syslog_manual_join.py
tests/test_ground_unattended_syslog_v2_stress.py
tests/test_job_center.py
tests/test_job_center_web_api.py
tests/test_trackside_ap_rename_export.py
=> 174 passed, 1 warning

Raw lifecycle / archive consumer combination
=> 88 passed, 1 warning

Site/project/identity isolation combination
=> 220 passed, 1 warning

Permission/path/task fail-closed combination
=> 466 passed, 3 warnings

Time/idempotency/revision/export combination
=> 346 passed, 3 warnings

Task Center finite transition model
=> 71 passed, 1 warning; 7 states x 7 target states enumerated

AP design calculation/engineering/history/workbook/workflow/repository suite
=> 65 passed, 1 skipped, 1 warning

RailApDesignView.test.ts
=> 20 passed
```

测试通过只说明隔离自动化契约成立。真实 WPS/Excel GUI、Electron 真实窗口、真实 AC/交换机、真实设备任务和低配 Windows 性能均保持 `NOT VERIFIED`；本批没有写入 Production 或 `D:\NetConsoleData-dev`。
