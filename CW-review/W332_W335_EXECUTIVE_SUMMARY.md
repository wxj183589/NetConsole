# W332–W335 增量独立审查摘要

## 结论

- 审计仓库：`wxj183589/NetConsole`
- 审计主线：`nc-v2`
- W331 参考基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 本轮实际远端基线：`d6042340c5e1164765ee2ff3b2db423ce50831e4`
- 增量规模：72 个提交；本轮只审查这段增量及其影响链。
- 独立审查分支：`cw/w332-w335-latest-delta-audit`

| 专项 | 状态 | 核心结论 |
|---|---|---|
| W332 FIT-AP 分表 | **FAIL** | 当前主线仍使用 `devices.kind='fit_ap'` 与 `fit_ap_ac`；未发现 `fit_ap_devices`、Radio/WLAN 独立实体表或已装配的 split Product API。 |
| W333 四库增量 | **PARTIAL** | `ProductRuntimeAdmission` 已增加四库只读身份预检，AC 恢复已保留原观测结果；但跨库实体引用仍大量使用未类型化的 `device_id`，FIT-AP 仍混在普通 `devices` 身份中。 |
| W334 采集引擎增量 | **PARTIAL** | Product 有限采集路由共享 `CollectionScheduler`；Ground 仍实际构造 `GroundTaskScheduler` 和 `DeepMrCollectionScheduler`。新 native Syslog link/Deep MR owner 文件明确写为未装配，不能作为正式 Product 接管证据。 |
| W335 未集成成果 | **PARTIAL** | A195/A196/A198–A201 的原始 tip 已进入主线；A192–A194、A197、A202、A203、D198 仍未进入主线；PR #163 仍为 OPEN/DRAFT。 |

## P0/P1 摘要

### P0：FIT-AP 实体边界尚未落地

当前 Static DDL 仍在 `src/netconsole/repositories/v2_integer_foundation.py:1375-1398` 创建普通 `devices` 表，并把 `fit_ap` 纳入 `kind`；`fit_ap_ac.fit_ap_id` 直接引用 `devices(device_id)`。`register_device`、`save_device`、普通设备批量入口也仍接受 `fit_ap`（同文件 `2527-2574`，`src/netconsole/backend/api/device_batch_import_export_router.py:19`）。

这不是 UI 遗漏，而是数据库、Repository、API 和普通设备写入口的共同模型问题。PR #163/A193/A194 与 A203 是候选实现，但均未进入 `nc-v2`，不能按已完成处理。

### P1：控制面仍有两套实际生命周期

Product Catalog 在 `src/netconsole/backend/v2_persistent_catalog.py:721-738` 创建共享 `CollectionScheduler`，有限采集路由在 `1348-1376` 注入该 scheduler；但正式 Ground runtime 在 `src/netconsole/services/ground_unattended/supervisor.py:155-168` 仍构造 `GroundTaskScheduler` 和 `DeepMrCollectionScheduler`。因此“没有发现某个 API 直接绕过 Catalog scheduler”不能等同于“全产品只有一个生命周期控制面”。

### P1：新原生能力仍有“代码存在但未装配”状态

`v2_product_deep_mr_contract.py:1-5`、`v2_product_deep_mr_owner.py:1-7`、`v2_native_syslog_link_delivery.py:1-6` 和 `v2_native_syslog_reporter_scope.py:1-6` 都明确声明未安装/未接入 Product。它们的单元测试不能替代正式 Product、Electron 或 Windows 证据。

## 测试与验收边界

- `git diff --check 9d2b3510358de1e63dd688dca97a763170a42bbb..d6042340c5e1164765ee2ff3b2db423ce50831e4`：通过，无 diff-check 输出。
- 当前 Linux 审计环境没有 `pytest`，`python -m pytest` 返回 `ModuleNotFoundError: No module named 'pytest'`；没有安装全局依赖，也没有把未执行测试写成 PASS。
- 本轮未执行 Product HTTP、Electron、Windows、真实数据库冷读、Golden 或现场测试，均为 **NOT VERIFIED**。
- 当前报告只引用源码、Git 祖先/patch-equivalent 关系和仓库内测试文件；不把测试文件存在等同于测试通过。

## ROG/DSH 下一步

1. 以最新主线重新整理 PR #163/A193/A194 的 split foundation；先让 `fit_ap_devices`、AC 从属约束、普通设备 CRUD 负向保护和初始化入口在同一候选中闭合。
2. 在 FIT-AP split 未闭合前，不接入 A203/D198 Renderer，避免形成“新 UI + 旧 mixed backend”的双模型。
3. 明确 Ground 两个 scheduler 的保留边界或完成迁移；必须提供正式入口到停止/排空/恢复的 Product 证据。
4. 对 native Syslog link 与 Deep MR prototype 明确“装配提交”或“实验资产”状态，不以当前测试作为正式能力证据。
5. 对已进入主线的 AC recovery、四库预检和 Syslog/Heartbeat 修复，在 Windows/Product 层补充真实执行记录。
