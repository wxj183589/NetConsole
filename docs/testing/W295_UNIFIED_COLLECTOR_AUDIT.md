# W295｜统一采集引擎调用链审计

## 结论

**状态：PARTIAL。** 本报告绑定当前远端 `nc-v2` 基线 `722534c1c46fdf6fe509d28e29c75e8b53eadbf4`。当前 Product 入口、有限 SSH 采集、AC/FIT-AP、交换机/LLDP、MR/MESH 以及 Heartbeat 的主要调用链均能从源码追踪到 V2 Task/Raw/Current/History 消费者。Syslog、Quick Ping、Heartbeat 和无人值守驻留计划包含长期监听或子进程等特殊生命周期，不是每一条都直接调用同一个 `run_catalog_collection`，因此不能仅凭公共函数名宣称“所有来源都已由同一 Engine 接管”。最新主线提交还强化了车辆质量跨源分配在读取/导出期间的漂移校验；该变化增强消费者边界，但不替代统一采集的 Windows/现场证据。本轮没有修改公共架构，也没有执行 pytest、Windows 或真实设备测试。

## 正式 Product 入口

```text
Electron entry.ts
  -> v2-product-entry.ts
  -> persistent-catalog-entry.ts:startSelectedPersistentCatalog(..., 'product')
  -> backend/v2_product_entrypoint.py --v2-product-child
  -> v2_persistent_product_child.py:serve_product_from_parent
  -> v2_persistent_catalog_child.py:serve_from_parent
  -> open_v2_persistent_catalog / Product-owned routes and runtime owners
```

证据：`apps/desktop_electron/src/main/entry.ts:4-13`、`v2-product-entry.ts:1-8`、`persistent-catalog-entry.ts:173-230`、`src/netconsole/backend/v2_product_entrypoint.py:75-84`、`src/netconsole/backend/v2_persistent_product_child.py:20-48,93-117`。

共享有限采集 admission 位于 `src/netconsole/backend/v2_persistent_collection_admission.py:68-84,140-215`：创建 `CollectionScheduler`，按 Product 是否共享设置活动槽位；`run_catalog_collection` 统一生成 job key、检查 lease/stop、提交 scheduler、等待 dispatch，并可预留 native SSH。`src/netconsole/core/v2_collection_engine.py:207-227` 提供有界 `CollectionEngine.create_scheduler`，`execute` 从 `:229` 起约束 adapter、Raw sink、parse/project、停止 token 和 deadline。

## Product 业务调用链矩阵

下表的“调度证据”指源码中能追踪到 V2 admission/scheduler 或明确的 Product native lifecycle；“执行成功”仍需运行/现场证据，不由静态路径替代。

| 场景 | Product Owner/入口 | 调度与执行器 | Raw/Tasks/Facts/Current/History | 状态 |
|---|---|---|---|---|
| AC 资源发现 | `v2_product_runtime_ac_resources.py`、`v2_persistent_ac_resources.py` | `run_catalog_collection` -> `run_native_finite_ssh_collection` -> AC host adapter | `v2_product_ac_resources_approval.py` admission/finish；AC resource Current/Facts 与 receipt 校验 | CODE VERIFIED；E2E NOT VERIFIED |
| FIT-AP 资源/光衰 | `v2_product_runtime_ac_resources.py`、`v2_product_runtime_optical.py`、`v2_persistent_fit_ap_optical.py` | 共享有限 SSH admission；optical owner 使用 `run_catalog_collection` | optical/AC-FIT-AP task finish、Raw receipt、Current/Facts/History readback | CODE VERIFIED；E2E NOT VERIFIED |
| 交换机端口 | `v2_product_runtime_switch_ports.py`、`v2_persistent_switch_ports.py` | `RuntimeSwitchPortOwner` -> `RuntimeFiniteSshDrainOwner` -> `run_native_finite_ssh_collection` | `finish_collection_task` 带 raw/receipt；`switch_port_current`/`switch_port_facts` 及 History | CODE VERIFIED；E2E NOT VERIFIED |
| 交换机 LLDP | `v2_product_runtime_switch_lldp.py`、`v2_persistent_switch_lldp.py` | 同一 native SSH drain 路径 | LLDP Current/Facts、task/history index、Raw binding | CODE VERIFIED；E2E NOT VERIFIED |
| 轨旁 AP | `v2_persistent_trackside_ap.py` 读取 Current/Raw proof；采集由 optical/switch native owners 提供 | 不在该只读页面重新采集；验证器要求现有 native source/Raw | 轨旁页面通过 `_verify_native_*` 校验证据 | CODE VERIFIED（consumer）；采集 E2E NOT VERIFIED |
| MR/MESH 在线采集 | `v2_product_runtime_mesh.py`、`v2_persistent_mr_mesh_link.py` | `RuntimeMrMeshOwner`/`RuntimeAcMeshOwner` -> `admit_collection_task`/`finish_collection_task` -> native SSH drain/online MR session | MR session rounds、task history、raw receipt；`_require_resident_mr_observations` 还校验原始 Raw 与端点 | CODE VERIFIED；实机 NOT VERIFIED |
| Quick Ping | `v2_product_quick_ping_batch.py`、`v2_product_runtime_quick_ping_recovery.py`、native quick-ping application | Product batch 持有 `CollectionScheduler`；native fping/desktop child 由 approved application 管理 | completion evidence、facts、collection_history_index、Raw slots | CODE/测试资产 VERIFIED；实机 NOT VERIFIED |
| Heartbeat | `v2_persistent_heartbeat.py` `_HeartbeatProductOwner` | `_start_scheduled` 以 `HEARTBEAT:site:device` key 提交 scheduler，再启动 `IntegerHeartbeatDesktopApplication`；停止检查 drained 并释放 ticket | heartbeat slots/window proof、heartbeat_facts、Current、task finish/recovery | CODE VERIFIED；实机 NOT VERIFIED |
| Syslog TCP/UDP | `v2_product_runtime_syslog.py`、`v2_product_runtime_syslog_history.py` | 受 Product approval/native listener lease 管理的常驻 socket/reader/writer；不是有限 SSH owner 的逐设备轮次 | Raw segment/receipt、parser spool、Facts/History、stop/drain/archive proof | CODE VERIFIED（特殊生命周期）；统一预算/长稳 NOT VERIFIED |
| 无人值守 | `v2_product_runtime_resident_plan.py` 及 dedicated owners | resident plan journal 绑定 MR/Heartbeat/Quick Ping/Syslog/交换机等 owner；暂停/恢复/冷启动 recovery 逐项核验 | plan generation、collection admissions、Raw locators、facts/current/history，失败不应覆盖有效证据 | CODE VERIFIED；Windows/冷启动 NOT VERIFIED |
| Job Center/History | Product API + `v2_persistent_collection_tasks.py` / History index consumers | 读取 Task/Session/History，不应重新派发隐藏采集 | task/session/collection_history_index/Raw locator 回读 | CODE VERIFIED（读取链）；分页与现场连续性 NOT VERIFIED |

## 统一生命周期核对

### 已看到的保护

- `run_catalog_collection` 在 dispatch 前检查 lease/stop，队列超时可以取消 pending admission；已开始的 owner 结果必须被等待，不把“未开始”伪装成完成。
- 有限 SSH owner 统一使用 `RuntimeFiniteSshDrainOwner`/`run_native_finite_ssh_collection`；失败路径大量调用 `finish_collection_task(... outcome="FAILED"/"DRAIN_UNCONFIRMED")`。
- AC/FIT-AP、交换机/LLDP、Heartbeat、Quick Ping 和 Syslog 代码均有 Raw receipt/file/locator 与 task/session 绑定校验。抽查路径见 `v2_product_runtime_switch_ports.py:205-293,345-418`、`v2_product_runtime_switch_lldp.py:182-299,358-411`、`v2_product_runtime_heartbeat_recovery.py:133-213,366-398`、`v2_product_runtime_syslog_history.py:461-484,682-715`。
- 最新 HEAD `3b7374d35b5b3b7070f474f8acbdab1e77c0db79` 增加/强化 `tests/test_v2_native_three_source_pause.py` 与 `tests/test_v2_product_cross_source_managed_drain.py`：三源 Quick Ping/Heartbeat/Syslog 暂停阶段的 stage、Raw 文件、Tasks、History facts、Current 和冷启动/恢复读回都有断言。该提交是测试证据增强，不是 Windows 或现场运行证据。

### 不能仅凭静态代码宣称完成的部分

1. **特殊来源是否纳入同一公共资源预算：PARTIAL。** Syslog listener 是持续 socket/线程写入，Quick Ping/Heartbeat 会启动原生子进程；它们有自己的 lease/approval/drain 保护，但本轮没有证据证明 Windows 进程、socket、句柄、Raw writer 在多源竞争和 8/24/72 小时下都服从同一资源预算。
2. **CollectionEngine 与 Product owner 的逐条对应：PARTIAL。** `CollectionEngine` 是公共有界契约；多数 Product 有限 owner 通过 `run_catalog_collection`/native SSH drain 调度，但特殊 resident/listener 路径需要 ROG 明确其“公共 Engine 接管”的验收定义，不能按是否直接 import `CollectionEngine` 判定。
3. **停止/排空/恢复：CODE VERIFIED；执行 NOT VERIFIED。** 代码有 `DRAIN_UNCONFIRMED`、recovery claim、Raw 保留和 task terminal checks；没有 Windows 真实进程树、Socket/文件句柄和跨启动日志。

## 旧 runtime / 非 Product 消费者

以下是独立审计必须保留的边界，不将其误判为正式 Product 已调用：

- `src/netconsole/backend/api/main.py:112-117,375-393,759,1458` 仍导入/构造旧 `OnlineMrApplicationService` 和 `JobCenterQueryService`；`src/netconsole/backend/electron_runtime.py:133,246-248,377-395` 仍存在 legacy startup guard/兼容入口。
- 当前 `scripts.architecture.check_runtime_paths` 与 `check_product_architecture` 均通过，说明架构护栏没有发现当前静态违规；但本轮没有完成打包后 import graph、Windows frozen executable 和旧入口不可达的实机证明。
- 结论：这些是 **非 Product/兼容或旧入口消费者候选**，不应被当作统一采集 Product owner；是否能最终隔离需 ROG 结合打包/启动验收处理。

## 需要 ROG 处理的任务

| ID | 任务 | 所需证据 |
|---|---|---|
| C295-01 | 定义 Syslog listener、Quick Ping、Heartbeat 与有限 SSH 的统一资源预算/生命周期边界 | Windows 进程树、socket/句柄、Raw writer、停止排空和多源并发报告 |
| C295-02 | 补齐 resident plan 多源恢复的真实执行验收 | 冷启动、强退、暂停 stage、部分启动失败、恢复后 Task/Raw/History 连续性 |
| C295-03 | 打包 Product 排除旧 API/旧 runtime 的最终证据 | frozen import graph、正式 Electron 启动日志、打包产物 SHA |
| C295-04 | 统一 Product 调用链文档中的“Scheduler/Engine 接管”定义 | 对每种特殊来源标记是 shared Scheduler、resident owner 还是受控 listener exception |

## 状态

- 源码调用关系：**VERIFIED（静态）**。
- 单元/集成测试执行：**BLOCKED**，当前 Linux 工作环境 `python -m pytest` 报 `No module named pytest`。
- 架构护栏：**VERIFIED**，`check_workspace_layout`、`check_runtime_paths`、`check_product_architecture` 均通过。
- Windows/真实设备：**NOT VERIFIED**。

