# D17｜独立 FIT-AP 四库及 Raw 身份引用矩阵

基线 `4e326890e7ac56a7f28178f9f6d227afa01e189b`；状态 PARTIAL（代码路径、表结构核证，不代表实际 Product 验收）。

| 存储 | 当前精确结构 | 目标实体引用与需要核验 |
|---|---|---|
| Static | `devices.device_id` + `fit_ap_ac.fit_ap_id/ac_id`，两端引用 devices；`fit_ap_segments.fit_ap_id`、`management_addresses/ports/source_device_bindings.device_id`、metadata 和 placement 投影共用设备表。 | `managed_devices/acs/fit_aps` 两种业务实体完全分离；AC subtype FK、AP 自有标识及 owner；独立 source_fit_ap_binding 或 typed binding，专用 placement/resource 表；禁止用普通 device 表回退查找 AP。 |
| Dynamic | `device_state.device_id` 无固化类型；`fit_ap_optical_current` 有 AP/address/interface/AC/source/generation/observed/evidence，`UNIQUE(fit_ap_id,address_id,interface)`；资源 Current `UNIQUE(ac_id,address_id)`＋resources_json。 | 保留业务原子发布和上一有效 Current；实体键显式区分、AP 归属快照与 source/generation 绑定，AC 资源 snapshot 含每个已匹配 AP 的显式 ID 或 UNKNOWN；不从当前地址反推身份。具体 Current 唯一键由 ROG 审核，不把新地址/周期作为本轮任务。 |
| Tasks | `tasks`、`sessions`、`collection_admissions(operation,device_id,address_id,role,source,generation,session,task,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator,...)`；optical_batch_origins 当前 `device_id` 当 AP，`ac_id!=device_id`。 | 同一 Scheduler/Owner/Engine，不另造任务体系。加入明确 `target_type`/独立 `fit_ap_id`（或已批准的全局 entity registry），AC 批采目标仍 AC；AP 单采目标 AP+owner+scope；写入前验证实际 site/root/owner/resource，任务历史允许已退役实体只读。SYSLOG 保持站点 scope，无需强造 AP target。 |
| History | `collection_history_index` 同 generic admission；`fit_ap_resource_facts` 中 task/session/site/ac/address/source/generation/observed/evidence/resources_json，无单行 `fit_ap_id` 列；`device_events.device_id`。Optical 历史由共享索引与 Raw/校验读回，不应声称存在独立 optical Facts 表。 | 每条 AP fact 必须可回查其 `site,ac_at_capture,fit_ap_id,target_type,task,session,source,generation,raw_locator/hash`；AC aggregate snapshot 保留整包，同时以成员索引区分 AP 确认与 UNKNOWN/AMBIGUOUS。已有历史按捕获 owner/revision，不按现在关联重写。退役后可查 Raw/History。 |
| Raw | `application/rail_transit/v2_persistent_fit_ap_optical.py:189-235` 生成 schema=1/2 receipt 包含 capture/target、observed time、size、raw_sha256、可选 assignment_period，再逐字节验证；AC 资源 `v2_persistent_fit_ap_resources.py:138-169,385-386` 读取捕获身份映射；generic `core/v2_identity_contract.py:113-146` StreamKey 和 sequence 是执行流身份，不是 AP 业务 ID。 | 保留原始 bytes/receipt 及其 schema 版本，统一绑定业务 typed identity tuple（site/root scoped）、AC 实际采集时归属、任务/会话/来源/代次、Raw locator + hash。不能用 Raw 流 token 或地址替代 AP 整数身份；Raw 始终不可变；保留旧 read-only 解析协议与新 schema 的分界。 |

**源码定位**：`v2_integer_foundation.py:297-339,588-632,1139-1253,1367-1500,1747-1772`；`repositories/v2_persistent_fit_ap_optical.py:161-186` 与 `v2_persistent_fit_ap_resources.py:99-149,169-219,328-354`；`repositories/v2_persistent_collection_tasks.py:168-246`；`backend/v2_persistent_fit_ap_resources.py:155-237,612-660`。固定 blob SHA 见 JSON。

## 跨库事务与应用级引用

- SQLite 不能在一个数据库文件的 FK 中引用另一个数据库文件。这不意味着当前完全无法原子提交：`_tasks_history_transaction` 已使用磁盘 Tasks 为主库、History/Dynamic 经 ATTACH、DELETE rollback journal mode、`PRAGMA synchronous=FULL`、site metadata pin 与 lease、`BEGIN IMMEDIATE`，optical terminal transaction 中同时更新 Current + completion/index。该局部代码应复用并实测 Windows 实际磁盘及故障，不另造第二 writer。Raw 文件、Static 发布及跨进程边界不在这一个 SQLite 附加事务中；不能标全链路 ACID。
- Capture 写入 Raw/receipt 后再解析，使用同笔可信任务 scope 提交；Current 仅在最新有效同实体证据时替换；历史有 raw locator/size/digest 与可核证 task/session/generation。失败、取消、DRAIN_UNCONFIRMED 保留已有 Raw/前一 Current，不将部分事实宣称成功。Raw 完成和 DB commit 之间 crash 要幂等重放，重复 receipt 不生成多份 facts；同 task/session/observation key 的不同 payload digest 必须拒绝并诊断。禁止静默清理残留证据。
- Static 归属变更/退休前检查活跃任务、捕获归属快照/expected revision，写入前重验身份，旧归属期间历史依 Raw 继续可读；读当前时旧 generation 或已退役 target 的结果不可覆盖当前有效行。
- 对账时按 operation 区分业务 target：SYSLOG site-scope 的五字段 NULL 是正式合法条件；AP optical 必须 AP + AC 关系；AC 资源的 task target 是 AC，成员不等于任务目标，UNKNOWN AP 不能伪造成 AC 的 AP facts。以 NULL-safe tuple/IS 比较 session/source/gen、明确 required 字段，不使用无条件 LEFT JOIN NULL 误判。
- 产品修复要求：只读诊断先报告不匹配，隔离恢复/replay 验证后由 ROG 决策；不自动修复生产根、不丢原始事件、不修改 V1。

## 最小完整对账

1. root/installation/site identity 与四库 schema family/layout/fingerprint。
2. 注册和活动 owner/typed target（Static）、source binding/generation、任务准入与资源锁；Raw/receipt 原始 size+SHA+scope。
3. task/session/action/outcome 与 History/index 的完整匹配；资源成员别名仅用于候选核证；数据不充分保持 UNKNOWN。
4. Latest Current 不被 stale/failed/out-of-order/duplicate 覆盖；capture owner 和历史位置不能被新 Static 改写；退役 AP 历史仍可查。
5. Windows 真实正式 GUI、下游读回、断电/任务冲突/异常退出、关闭重开及现场验证由 ROG 执行。本轮只读副本 9001 两行索引，未做 Raw 文件重读，D20 尚待提供。

验收等级：本轮 CODE + DATA_SCHEMA 证据通过；跨库引用局部检查通过且发现一个 AP 缺 AC；完整 Product/D20 NOT VERIFIED。
