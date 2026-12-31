# W329｜四库身份与证据引用审计

## 1. 结论

**状态：PARTIAL。**

当前四库的任务/receipt/事实骨架已经存在，但 FIT-AP 的实体根仍然是混合的：

- Static：`devices.kind='fit_ap'` + `fit_ap_ac`；
- Tasks/History admission：公共 `device_id` 字段，没有 FIT-AP 类型字段；
- Dynamic：AP 光衰表有 `fit_ap_id`，但主要只有 `CHECK`，没有 `fit_ap_devices` FK；
- AC resource current/facts：以 `ac_id` 为执行/盘点主体，AP 细节主要在 `resources_json`；
- Raw/compat 历史：另有 `ap_uuid/ac_device_uuid/ap_identity` 键。

分表后必须把“执行主体 AC”和“观测对象 FIT-AP”同时写入、同时校验；不能用 AC ID 代替 AP ID，也不能用普通 `device_id` 猜 AP。

## 2. 四库当前职责与证据

### Static

证据：`src/netconsole/repositories/v2_integer_foundation.py:1367-1411`。

- `devices` 保存所有当前实体，包括 AP；
- `fit_ap_ac` 保存一对一当前 AC 归属；
- `fit_ap_segments` 保存 AP 与区间关系；
- assignment/controller/mac period 附表保存替换和归属历史。

当前已经有 `retired`、assignment period、controller transition 等有价值能力；这些应迁移到以 `fit_ap_devices` 为根的新 Static，而不是删除。

### Tasks

证据：`v2_integer_foundation.py:1474-1485`、`295-318`。

- `tasks` 具备 parent task；
- `collection_admissions` 通过 task/session、operation、source/generation、`device_id`、receipt file/raw locator 建立采集 admission；
- 对 `FIT_AP_OPTICAL`、`AC_FIT_AP_RESOURCES` 等操作已有枚举和 evidence 字段。

缺口：`device_id` 没有实体类型；同一个整数在新分表中可能分别属于 `devices` 或 `fit_ap_devices`。必须改为：

```text
target_kind = 'device' | 'fit_ap'
target_device_id   -- target_kind=device 时必填
target_fit_ap_id   -- target_kind=fit_ap 时必填
```

或采用等价的两列 typed contract。不能保留一个无类型的 `device_id`。

### Dynamic

证据：`v2_integer_foundation.py:1139-1253`。

- `fit_ap_optical_current` 记录 `fit_ap_id/ac_id/address_id/source_id/generation_id/evidence`；
- `fit_ap_resource_current` 以 `ac_id/address_id` 记录资源快照；
- `fit_ap_resource_facts` 记录 task/session/AC/source/generation/evidence。

风险：`fit_ap_optical_current.fit_ap_id` 只是正整数 check，无 AP 表 FK；`fit_ap_resource_current` 的 `resources_json` 可能承载多个 AP，却没有逐 AP 的关系表/typed child row。分表后需要：

1. `fit_ap_optical_current.fit_ap_id -> fit_ap_devices`；
2. AC 资源快照内的每一条 AP 必须有 `fit_ap_id`；
3. AP 盘点的未核证/冲突结果也必须有 typed identity state，而不是只存在 JSON；
4. Dynamic failure 不覆盖已有 Current，继续复用现有证据状态合同。

### History

证据：`v2_integer_foundation.py:320-339`、`1486-1510`、`1605-1612`。

- `collection_history_index` 有 task/session/site/operation/source/generation/device_id/outcome/receipt/raw locator；
- `device_events`、Quick Ping、Heartbeat 等历史表有 `device_id`；
- `fit_ap_resource_facts` 在 History 表集合中存在。

风险：历史 index 与 FIT-AP 事实若只写裸 `device_id`，分表后回放可错绑；必须把 AP typed identity 写进历史 index、fact、事件和 Raw receipt 元数据。

## 3. Raw/Facts/Current/History 目标流

```text
AC wireless admission
  -> Tasks: task_id + session_id + generation + target_kind=AC_SOURCE
  -> Raw: immutable receipt(raw_file_id, receipt_sha256, AC executor, observed AP evidence)
  -> Facts: one row per AP with fit_ap_id, ac_id, task/session/generation, parse outcome
  -> Current: only valid/new AP projection; failed parse keeps prior Current
  -> History: immutable AP event/fact with fit_ap_id + AC assignment period + raw locator
```

针对单个 FIT-AP 光衰：

```text
target_kind=fit_ap
fit_ap_id=N
executed_by_kind=device
executed_by_device_id=AC_ID
receipt -> facts -> current/history
```

这两个身份必须同时保留。只写 `device_id=AC_ID` 无法表达观测对象；只写 `fit_ap_id=N` 无法表达哪个 AC 执行了本次 `dis wlan ap all`。

## 4. 跨库校验规则

在没有 SQLite 跨文件外键时，应用层每次写入至少检查：

| 检查 | 失败行为 |
| --- | --- |
| `fit_ap_id` 存在且未退役 | 拒绝写入；保留 Raw receipt。 |
| `fit_ap_id` 当前 `ac_id`/assignment period 与采集快照一致 | 标记冲突/过期，不发布 Current。 |
| `ac_id` 存在且 kind=AC | 拒绝把普通设备当执行 AC。 |
| task/session/generation 与 Raw receipt 相同 | 拒绝 Facts/Current/History 断链。 |
| receipt digest/raw locator 与 Facts 一致 | 拒绝伪造/错配事实。 |
| History 回放的 AP typed identity 与 Static 当前/历史关系可解释 | 不可解释时显示 UNKNOWN/UNLOCATED，不猜测。 |
| AP 退役后写入 | 只允许历史/恢复读取，不允许新采集 admission。 |

## 5. 删除与更新审计

### AP 消失

- Static `fit_ap_devices` 保留；
- Dynamic Current 变为 offline/unknown 语义，不能物理删除；
- History 写 AP_OFFLINE/未观测事件，Raw 保留；
- 下一次 AC 盘点可以恢复当前状态，但不新建身份。

### AP 更换

- 新物理 AP 使用新 `fit_ap_id`；
- 位置和名称可以由明确的 predecessor/successor 业务关系继承；
- 旧 AP 的 History/Raw 继续以旧 ID 回放；
- 不能仅用 IP、名称或位置将新旧 AP 合并。

### AC 更换

- `fit_ap_devices.ac_id` 更新为新 AC，增加 assignment/controller period；
- 旧 AC 归属历史保留；
- 旧 AC 的晚到结果不得覆盖新 AC 当前；
- 新采集只接收当前归属/代次。

## 6. 当前实现保留与迁移

| 当前能力 | 处理 |
| --- | --- |
| task/session/generation、raw receipt、evidence digest | 保留并复用；只迁移 target typed reference。 |
| `fit_ap_assignment_periods`、controller transitions、MAC periods | 保留语义，根键改为 `fit_ap_devices.fit_ap_id`。 |
| `fit_ap_resource_current/facts` AC 资源快照 | 保留 AC 级任务，但增加逐 AP typed facts。 |
| `core/database.py` UUID history/retention | 不删除；先隔离并确定是否仍为正式 Product consumer，再决定迁移/归档。 |
| `ap_entities` | 不把它升级为新的身份权威；如果仍是兼容层，明确 adapter 边界。 |

## 7. 四库实施门禁

只有以下条件全部满足才可进入 fresh Schema 实施：

1. Static DDL 中没有 `devices.kind='fit_ap'`；
2. `fit_ap_devices`、Radio/WLAN 子表、AC FK 和约束已存在；
3. Tasks/History target 已是 typed；
4. Dynamic/History AP facts 有 AP FK/typed reference；
5. ordinary Product API 负向测试通过；
6. AC wireless discovery 的 Raw-first、Facts、Current、History Product 测试通过；
7. AP 消失、换机、AC 更换、同 ID/同 IP 负向场景通过；
8. 旧 UUID layer 的运行依赖已明确隔离。

**当前状态：BLOCKED（上述门禁尚未满足）。**

