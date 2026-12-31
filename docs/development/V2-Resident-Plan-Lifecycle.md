# NetConsole V2 常驻计划与原始执行证据

接口基线为 `nc-v2` 的 `b29ca68cc408e4b494360ae41a8979510098e8fc`。正式桌面任务中心通过常驻计划区管理保存的计划，Ground 页继续显示当前采集状态。本文描述正式桌面路由、数据来源和已有隔离验证覆盖范围。[任务中心组件](../../apps/desktop_renderer/src/views/job-center/ResidentPlanManager.vue) · [Ground 入口](../../apps/desktop_renderer/src/views/rail-transit/GroundNativeEntry.vue)

## 保存与管理

以下计划操作以 `/api/v2/integer/unattended` 为前缀。需已认证的桌面会话，查询参数只接收当前 `site_id` 和 `launch_id`。读取返回 `schema_ready`、`revision`、`plan` 和 `management`。[正式路由](../../src/netconsole/backend/v2_persistent_unattended.py) · [Catalog 管理实现](../../src/netconsole/backend/v2_persistent_catalog.py)

| 请求 | 请求体及确认条件 |
| --- | --- |
| `GET /plan` | 读取已保存配置、目标审查、计划状态和可用动作。`plan` 与 `revision` 在无保存计划时为 `null`。 |
| `PUT /plan` | `{plan, expected_revision, syslog_revision}`，首次保存使用 `expected_revision: null`。重新审核当前地址，启用 Syslog 时验证已审查的监听配置版本。 |
| `POST /plan/pause` | `{expected_revision, action_token}`。排空确认且回读为 `PAUSED` 时返回 200。202 表示仍待确认，有权限时可使用新回包的 token 继续确认。 |
| `POST /plan/resume` | `{expected_revision, action_token, syslog_revision}`，无 Syslog 使用 `null`。202 附 `start_results`，需继续核对各 Owner 的准入与后续结果。 |
| `DELETE /plan` | `{expected_revision, action_token}`。排空可确认且动作获准时删除，回读 `plan: null`。原执行证据仍可用历史接口读取。 |

任务中心使用 Host 返回的 `can_pause`、`can_resume`、`can_delete`。状态包括 `ABSENT`、`READY`、`STOPPED`、`PAUSED`、`STARTING`、`ACTIVE`、`PAUSE_PENDING`、`STOP_PENDING` 和 `BLOCKED`。动作 token 绑定当前启动、计划代次、计划摘要、生命周期日志版本和所选管理地址的角色版本，按回包原样提交。主备互换及换回会使相关令牌失效，恢复前需重新读取审查结论。代次从 1 起，线上使用十进制字符串。保存和修改用计划修订号做条件写入，删除在同一 Static 事务中推进代次。409 时重读后再判断能否操作，400 表示请求形状无效，401 表示桌面会话欠缺，403 表示写入权限不可用，503 表示租约或读链暂不可用。[计划事务](../../src/netconsole/repositories/v2_persistent_unattended_plan.py) · [Renderer API](../../apps/desktop_renderer/src/api/v2IntegerUnattended.ts)

E203 在 `ea3bfd101985fdd5d4e58d02e677a90e4194cb88` 接通独立的 `mr_radio_targets` 周期计划。一次选择一个 MR 整数设备、管理地址 ID、当前角色、地址和 Radio 1–3，周期为 5–3600 秒。Static schema 29 保存选择，原 MR Radio Owner 负责执行和排空。错误地址角色请求返回 409，Static 保持逐字节一致，备份及凭证零新增。合法变更按正式写入流程备份并可冷读原修订号。[目标契约](../../src/netconsole/core/v2_unattended_plan_contract.py) · [保存回归](../../tests/test_v2_saved_unattended_plan.py)

Quick Ping、Heartbeat 和 MR 的目标地址已关闭时，审查回包保留原 `address`、`role` 和整数身份，状态为 `UNAVAILABLE`，原因是 `ADDRESS_CLOSED`。桌面可读取计划及其管理权限。保存或恢复时，正式 Owner 仍按当前有效端点审查。计划暂停操作处理原计划意图并保留配置。`POST /cycle/stop` 对应当前有限轮次的精确 `generation`，`POST /stop` 对应当前启动的全局排空，Syslog 专用停止操作接受原 Run 和 Session。[目标审查](../../src/netconsole/backend/v2_unattended_plan.py) · [关闭地址消费者回归](../../apps/desktop_renderer/src/views/job-center/ResidentPlanManager.test.ts)

## 当前执行与下次可执行时间

只有当前活动意图与当前运行证据关联成功时，`management.execution` 才有值。其余情况下回包为 `null`。快照包含 `active`、`state`、`rounds_started`、`rounds_completed`、`last_execution_round`、`last_execution_time_ns`、`next_eligible_time_ns`、`last_execution_results` 和 `members`。时间使用十进制纳秒字符串或 `null`。下一次可执行时刻来自运行中的等待状态，停采、受阻或缺少精确证据时显示空值。[实时投影](../../src/netconsole/backend/v2_resident_plan_execution.py) · [定向回归](../../tests/test_v2_resident_plan_execution.py)

聚合周期的 `members` 为空，上一轮结果按 Owner 返回，交换机条目可含原 Task、Session、设备、地址、来源、generation 和 Raw 收据。独立运行的 MR Mesh-Link、AC Mesh-Link 带 `members`，每行由原设备、地址 ID、地址和角色标识，并附独立轮次、时间和最近结果。Ground 的 `GET /status` 继续提供当前整体 `cycle`。历史接口的分页顺序由持久来源键决定，界面的实时最近轮次与下次运行时间来自上述活动快照。

## 执行历史及任务细节

首次载入可传 `include_latest=1`，响应追加 `latest_completed`。该字段按可核证的持久完成时间选取最近终态，值为完整执行记录或 `null`。与执行历史使用相同代次范围，省略代次时可跨保留代次。页面显示该记录的计划代次和原启动实例，同时从活动快照读取实时状态和下次可执行时间。带游标的请求使用普通分页。若最近结果读取失败，页面仍尝试读取普通历史。

`GET /api/v2/integer/unattended/plan/executions` 需要当前 `site_id` 和 `launch_id`，可传 `plan_generation`、`cursor` 和 `limit`。默认每页 20 行，范围 1–50。省略代次时查询当前局点保留的所有可确认代次。响应回显请求局点、启动和代次，包含 `items`、`next_cursor` 及 `unindexed_sources`。游标只用于相同局点及代次筛选，`null` 表示末页。[历史路由](../../src/netconsole/backend/v2_product_resident_plan_execution_routes.py) · [原始归因与分页](../../src/netconsole/backend/v2_product_resident_plan_execution_history.py)

先按激活序号降序，再按固定来源顺序，再按该来源的轮次或原始键降序。来源顺序为 `SWITCH`、`FIT_AP_OPTICAL`、`MR_MESH_LINK`、`SYSLOG`、`AC_FIT_AP_RESOURCES`、`AC_MESH_LINK`、`QUICK_PING`、`HEARTBEAT`、`MR_RADIO_STATISTICS`。射频来源追加在末尾，既有游标来源编号继续有效。混合交换机轮次的 AC 任务归入该轮。Quick Ping 按原轮分组，Heartbeat 按原窗口分组，Syslog 可显示已确认分配但没有消息分片的原 Run。缺少来源索引时使用 `unindexed_sources` 报告覆盖缺口。原任务归因只接受准入、认领或持久运行凭证。射频计划回读以原周期、Task、Session、History 和 Raw 为证据，保留零轮及预派发失败的边界。[归因实现](../../src/netconsole/backend/v2_product_resident_execution_origins.py) · [跨启动与范围回归](../../tests/test_v2_product_resident_plan_execution_history.py) · [射频强退回归](../../tests/test_v2_product_mr_radio_cycle_managed_restart.py)

每行含 `execution_key`、`plan_generation`、`activation_sequence`、`origin_launch_id`、`source`、`round_number`、`run_id`、`parent_task_id`、`state`、执行时间、失败原因及 `tasks`。子项带原 `task_id`、`session_id`、操作、状态、结果、准入时间和可用的结束证据。`history` 为 `null` 或含 `fact_count`、`raw_receipt_sha256`。缺少终态 History 或 Heartbeat 窗口证据时，执行可能为 `UNCONFIRMED`。`RAW_ONLY` 保留原始证据和单独的任务结果。计划删除或启动切换后，只要原始链路仍可验证，历史继续用原身份显示。

| 证据入口 | 读取方式 |
| --- | --- |
| 单任务 | `GET /api/v2/integer/tasks/{task_id}?site_id&requested_launch_id`，按原 Task ID 读取，并与所选历史的原 Session 和操作核对。查询使用当前 `requested_launch_id`，历史的 `origin_launch_id` 用于识别原执行。 |
| 轨旁 AP 光衰父任务 | 在历史行使用 `parent_task_id` 调用同一详情接口。`FIT_AP_OPTICAL_PARENT` 的 `session_id`、`completed_at_ns`、`outcome`、`fact_count` 为 `null`。任务状态与独立 `business_status` 一起读，后者可为 `SUCCESS`、`PARTIAL_SUCCESS`、`FAILED`、`CANCELLED`、`DRAIN_UNCONFIRMED` 或 `null`。`batch` 含 `cancel_requested`、`counts`、`by_operation`。总数等于已结算、待执行、运行中、排空未确认之和。已结算等于有效观测、仅 Raw、失败、取消之和。 |
| AC/FIT-AP 独立批次 | `GET /api/v2/integer/catalog/ac-fit-ap-resources/batch/status`，支持当前活跃批次或精确历史批次及原 Task/Session 读取。 |
| Ground 交换机与 LLDP | 使用 `/status.cycle` 和 `/plan/executions` 的原生轮次、原 Task/Session。轨旁父任务包含交换机子项时，按该父任务的 `by_operation` 回读。 |
| 原始文件 | `GET /api/v2/integer/tasks/history/{task_id}/raw?site_id&requested_launch_id&session_id&receipt_sha256`。使用同一历史项的 Task、Session 和收据，下载时核对服务端回显的收据及内容摘要。缺少收据时界面不提供保存操作。 |

普通任务历史列表按有 Session 的采集任务分页。轨旁跨来源批次先由常驻执行历史取得精确父任务 ID，再单独读批次；原始文件按有收据的子任务分别保存。[任务和 Raw 路由](../../src/netconsole/backend/v2_product_tasks_history.py) · [AC 批次路由](../../src/netconsole/backend/v2_persistent_ac_resources.py)

A183 的主线消费者基线为 `96fdaa9f23ae749c98e1b7b83d772bea2cf8593c`。任务中心分别呈现 `state` 和 `business_status`，包括调度 `FAILED` 与业务 `PARTIAL_SUCCESS` 同时存在的情况。批量计数直接读取 `batch.counts`，列出仅 Raw、待执行、运行中及排空未确认。前端直接使用 [父任务 DTO 解码器](../../apps/desktop_renderer/src/api/v2CollectionHistory.ts)。主线 Resident Plan、任务中心、Ground 和 API 共 280 PASS，类型检查通过。来源 `750673ba2` 另有正式父批 SQLite 与路由 10 PASS。

## 冷启动恢复

静态计划保存选定的资源身份。运行日志保存激活、认领、停止和撤销的证据。冷启动先检查是否有上次启动的未完停止请求。若存在，继续确认原 Owner 排空和撤销，保留 `PAUSE` 意图。对可恢复的激活，正式 Owner 先核对原启动、代次、认领、目标及各来源所需的持久证据，再经当前运行的正式准入启动。缺少所需证据时保留待确认或受阻状态。已撤销的暂停保留保存计划，用户可重读后按当前权限恢复。换址后新采集用经审核的当前地址，原任务历史按原身份继续关联。[计划生命周期日志](../../src/netconsole/backend/v2_product_runtime_resident_plan.py) · [生命周期隔离回归](../../tests/test_v2_product_runtime_resident_plan.py)

## 验证范围

生产路由、Renderer 管理组件、隔离 SQLite 持久证据、精确 Task/Session/Raw 和重启历史覆盖见上述回归。Windows 正式包、实际 GUI、全站设备、真实数据及长时间无人值守验收仍以专项记录为准。[采集引擎验收](V2-Collection-Engine-Acceptance.md) · [四库验收](V2-Four-Store-Acceptance.md)
