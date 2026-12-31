# W330-03｜四库完整接管增量审计

## 1. 状态总览

总体状态：**PARTIAL**。

当前四库已有明确的 Static/Dynamic/Tasks/History 目录和 Raw receipt 绑定，但 FIT-AP 仍是 `devices.device_id` 的 kind 分支，跨分表要求的类型安全引用尚未实现。

## 2. 当前职责与证据

### Static

`src/netconsole/repositories/v2_integer_foundation.py:1367-1456` 定义 Static 的 `devices`、`management_addresses`、`ports`、`fit_ap_ac`、`fit_ap_segments`、sources/generations 等。当前 `devices` 仍允许 `fit_ap`；`fit_ap_ac.fit_ap_id` FK 到 `devices.device_id`。

结论：Static 能表达 AC/AP 关系，但不能证明 FIT-AP 已独立实体化。

### Dynamic

`v2_integer_foundation.py:1139-1166,1228-1253` 定义 `fit_ap_optical_current`、assignment periods、`fit_ap_resource_current` 等。光衰表含 `fit_ap_id`，资源 Current 以 `ac_id,address_id` 为唯一键。

结论：光衰与 AP 的当前投影有 AP 字段；AC 资源盘点结果的 Current 主要表达执行主体/地址，必须在分表后明确 AP 观测对象。

### Tasks

`v2_integer_foundation.py:1474-1485` 创建 `tasks`/`sessions`；`v2_persistent_collection_tasks.py:247-279` 的 `collection_admissions` 使用 `device_id,address_id,source_id,generation_id,role`。没有 `entity_kind` 或 `fit_ap_id` 专属字段。

结论：当前模型因 AP ID 与普通设备 ID 共用而可运行，但这不是分表后的安全合同。

### History/Facts/Raw receipt

- `v2_integer_foundation.py:1486-1514` 的基础 `device_events`、Quick Ping history 使用通用 `device_id`。
- `v2_integer_foundation.py:1241-1253` 的 `fit_ap_resource_facts` 含 `task_id/session_id/ac_id/address_id/source_id/generation_id`，没有显式 `fit_ap_id`。
- `v2_persistent_collection_tasks.py:488-527` 将 Tasks terminal evidence 与 `history_db.collection_history_index` 的 task/session/source/generation/device/address/role 及 Raw receipt 字段逐项对齐。
- `backend/v2_product_tasks_history.py:220-281` 通过 task/session/receipt SHA 读取 Raw，并检查 committed Tasks/History 绑定。

结论：Raw receipt→Tasks/History 的完整性保护是现有能力；实体类型与 FIT-AP 观测对象的边界仍需改造，不能把 receipt 完整性等同于 FIT-AP 身份完整性。

## 3. AC 执行主体与 FIT-AP 观测对象

当前 `fit_ap_resource_facts` 只保留 `ac_id` 和地址维度，AC 作为采集主体的表达清晰；但若该事实同时代表多个 AP 资源，必须有 AP-level identity/typed reference 以支持：

1. 同一 AC 下多个 FIT-AP 的事实隔离；
2. AP 消失/恢复与历史回放；
3. 同地址复用或换机不覆盖旧 AP；
4. Raw receipt 与某个 AP 观测对象的可追溯绑定。

这是分表实施前的 P0/P1 合同缺口，不是本轮修改项。

## 4. 风险矩阵

| 风险 | 级别 | 证据 | 状态 |
| --- | --- | --- | --- |
| FIT-AP 与普通设备共用 Static 主键所有权 | P0 | `devices.kind` + `fit_ap_ac` FK | FAIL |
| Tasks/History 通用 `device_id` 在分表后失去类型 | P0 | `collection_admissions`、`device_events` | BLOCKED |
| Raw receipt 完整但实体归属不够显式 | P1 | `collection_history_index` 绑定 receipt，不含 entity kind | PARTIAL |
| AC resource Facts 缺少显式 AP 观测键 | P1 | `fit_ap_resource_facts` DDL | NOT VERIFIED |
| 四库跨 SQLite 无 DB-level FK | P1 | Tasks/History 使用 attached/readback contract | PARTIAL |
| 冷启动 schema 结构可读 | P2 | `v2_integer_foundation.py` exact-table checks | NOT VERIFIED |

## 5. 验收标准

在 FIT-AP 分表进入主线前，至少需要：

- Static：`fit_ap_devices` 独立主键、AC FK、唯一约束和不可混入 `devices` 的约束。
- Tasks：任务目标显式区分 AC executor 与 FIT-AP observer；task/session/generation/receipt 保持类型一致。
- Dynamic：Current 的 AP-level rows 不可被同数字普通设备行覆盖。
- History：回放能从 AP identity 找到 task/session/generation、Facts 和原始 receipt。
- Raw：原始证据保留并带有 typed target/reference，不依赖裸整数推断。
- 冷读：重启后跨库 integrity check 发现错绑时拒绝发布 Current，不覆盖有效历史。

## 6. 不应重复开发

现有 `v2_persistent_collection_tasks.py` 的 Raw/Tasks/History terminal consistency 和 `backend/v2_product_tasks_history.py` 的 Raw readback 应复用。需要补的是实体类型/观测对象合同，不是第二套 History 或第二套 Raw receipt 系统。
