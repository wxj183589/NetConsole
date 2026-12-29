# W078–W082 V2 消费者覆盖与生产依赖核查

复核基线：`636016b44ee3179d6e7a41472f27acd6d39fc885`（GitHub `nc-v2`）

本记录只描述源码和定向测试能够证明的范围，不把 Mock、Linux 环境回归或分支提交等同于真实设备验收。

## W078：统一采集消费者覆盖

| 来源 | 正式 Renderer / API 证据 | V2 后端/生命周期证据 | Raw/Facts/History 证据 | 当前结论 |
| --- | --- | --- | --- | --- |
| AC / FIT-AP 资源 | `AcResourceBatchEvidence.vue`、`AcFitApConnectionHistory.vue`、`AcFitApHistoryEvents.vue`；`v2CollectionHistory`、`v2AcFitApConnectionHistory` | `v2_persistent_catalog_child.py` 将 `AC_FIT_AP_RESOURCES` 交给 `runtime_finite_owners`；任务状态来自持久化 Tasks | 历史页校验 `site_id/launch_id/operation/device_id/address_id`，Raw 通过 task receipt 读取 | 已接入原生入口；AC/FIT-AP 身份与地址边界由消费者校验 |
| FIT-AP 光衰 | `V2FitApOpticalPanel.vue`、`TracksideSiteOpticalHistory.vue`；`v2OpticalParent` | `v2_product_runtime_optical.py` 暴露批次、取消、恢复与精确任务控制 | 光衰 History、Raw receipt、Current index 由同一 scope 读取 | 已有完整消费者；真实设备稳定性未在本轮验证 |
| 轨旁 AP | `TracksideApBusinessView.vue`、`V2TracksideApBusinessPanel.vue`；`v2TracksideAp` | 轨旁业务入口使用整数 Catalog 和原生任务链 | 业务事实和历史入口使用整数 `site/device/address` | 页面/API 存在；统一常驻计划的现场覆盖仍由 ROG 线路验收 |
| 交换机 / LLDP | `V2SwitchLldpPanel.vue`、`V2SwitchBatchPanel.vue`、`DeviceArchiveNativeWorkspace.vue`；`v2SwitchPortInventory` | `v2_persistent_catalog_child.py` 的 `SWITCH_LLDP` / `SWITCH_PORT_INVENTORY` owner 路由 | Archive 页面从 persisted Tasks 读取 History，Raw 使用 receipt 和精确地址 | 已接入；本轮修复了续页失败的消费者状态保护 |
| MR Mesh / MESH | `MrMeshLinkPage.vue`、`NativeMrArchiveWorkspace.vue`、`GroundArchiveWmeshSwitches.vue`；`v2NativeMrHistory`、`v2CollectionHistory` | `MR_MESH_LINK` 由 `runtime_finite_owners` 管理；旧高风险解析任务仍保留兼容入口 | native/imported MR 页面分别读取 History、Raw、Facts/Task 关联；WMESH 使用独立 Syslog API | 消费者来源已分离；旧 Online MR/MESH 高风险任务不能仅凭页面存在宣称统一接管 |
| WMESH / Syslog | `GroundArchiveWmeshSwitches.vue`、`SyslogPage.vue`；`v2CopySyslogHistory`、`v2IntegerSyslog` | syslog owner / closed-listener 恢复逻辑在 `v2_product_runtime_resident_*` | `syslog-facts`、unassociated facts 及原始报文下载路径独立 | 已有原生查询/导出；冷启动和长周期需 Windows/现场回归 |
| Quick Ping | `QuickPingPage.vue`、`GroundNativeLiveSummary.vue`；`v2IntegerHistoryIndex`、`v2UnattendedExport` | `QUICK_PING` 属于 unattended/resident plan 的有限 owner | History index、fact/raw receipt 和时间窗口导出使用同一 selection | 消费者完整；Admission/owner 回归受环境限制 |
| Heartbeat | `HeartbeatPage.vue`、`V2IntegerHeartbeatView.vue`；`v2IntegerHistoryIndex` | Heartbeat 使用 resident plan / heartbeat owner；本地 desktop heartbeat worker 是 owner 内部 worker，不是独立 Scheduler 证据 | heartbeat fact/raw evidence 与 History index 绑定 | 消费者完整；需要真实 Windows 重启/排空验收 |

### W078 结论与缺口

没有发现一个可以仅由独立 Renderer 修复确认的“绕过统一 Owner/Scheduler”的生产缺陷。源码中存在 `v2-config-batch`、`integer-desktop-heartbeat`、`fping-finite-raw-reader` 等线程，但它们位于 V2 owner/batch 内部，并在调用链中使用共享 scheduler；不能据此判定重复调度。需要 ROG 继续提供所有来源的统一生命周期证明和现场验收矩阵，网页线路不修改公共引擎。

## W079：四库一致性

当前消费者契约都以整数 `site_id/launch_id/device_id/address_id` 和 task/session/receipt 为边界，未发现页面用 IP 替代设备身份的证据。已有 Raw pair 回归覆盖 Raw receipt 与 History/Current 绑定；设备地址管理回归覆盖主备地址、替换和失败发布路径。

本轮定向证据：

- `tests/test_v2_persistent_raw_pair.py`：`10 passed`。
- `tests/test_v2_persistent_management_address.py`：Linux 环境下前 7 项通过，第 8 项因 `persistent V2 publication requires Windows native rename` 停止；不是本轮 Renderer 修复引入。
- W080 集成后的设备 Archive 消费者测试：`35 passed`；类型检查通过。

尚未通过的跨库 resident suite 不能伪报完成：集中失败在 resident admission 返回 `409` 和 Windows-native rename 约束，需在 Windows/受控运行时复验。四库公共事务和 Schema 本轮没有修改。

## W081：无人值守消费者复核

`v2_product_runtime_resident_plan.py` / `v2_product_runtime_resident_switch.py` 提供保存计划恢复、原 owner 绑定、停止排空和恢复前证据检查；`v2_persistent_catalog_child.py` 将 AC、FIT-AP、交换机、MR Mesh、Syslog、Quick Ping、Heartbeat 等有限业务接入 `runtime_finite_owners`。当前没有证据证明所有来源已完成真实设备冷启动、重启恢复、长周期排空和防重复采集验收。

活动远端线路与共享范围：`D144-switch-backup-address`、`C140-ac-connection-history-identity`、`E155-local-mesh-analysis-evidence`、`F151-ac-resident-recovery-stop`、`F150-heartbeat-cycle-drain-retry`、`G015-retire-unused-mr-scheduler` 等仍在修改设备/历史/常驻生命周期相关文件，网页线路不修改 Scheduler、Owner 或公共计划接口。

## W082：Legacy 生产依赖

主线源码实测：

- `legacy_tasks.py` 仍有 **27** 个 `job.task_type` 分支。
- `legacy_handler(...)` 兼容 Handler 仍有 **24** 个。
- `docs/dev/legacy-task-inventory.md` 将 13 项列为有生产引用、7 项列为测试/契约证据、9 项列为未找到独立调用方但需领域核验；其中 HIGH 风险项包括 Online MR、MESH 解析/派生和报告导出。

因此本轮没有删除 Legacy 代码，也没有把“页面已原生化”当作任务运行链已迁移。仍有正式消费者或高风险持久化/解析职责的分支必须由对应领域先固化 DTO、取消、失败恢复和证据边界，再逐项迁移。nc-v1 未修改。

## 环境和交付边界

- Renderer 相关覆盖回归：7 个文件、`135 passed`。
- W080 生产修复已集成到 `nc-v2`，主线 SHA 为 `636016b44ee3179d6e7a41472f27acd6d39fc885`。
- 未执行全量测试、完整构建、Windows 打包或真实设备验收。
- ROG 本地工作区无法通过当前协作连接读取；只核对了 GitHub 活跃远端 refs，因此不能排除未提交本地修改。共享文件冲突已记录，后续合入应由总控重新核对。
