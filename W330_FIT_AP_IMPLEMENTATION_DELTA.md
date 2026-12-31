# W330-01｜FIT-AP 分表增量审计

## 1. 基线与增量

- 远端 `origin/nc-v2`：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 本地审计 HEAD：同上
- W329 审计基线：同上
- `git log 9d2b351..origin/nc-v2`：无输出

因此本轮没有新的主线生产代码可升级 W329 结论。W329 报告属于独立审计分支，不是生产合入。

## 2. 实施状态

| 目标 | 状态 | 代码证据 |
| --- | --- | --- |
| `fit_ap_devices` 独立表 | `NOT_STARTED` | 全仓库未发现生产 DDL/Repository 使用该表。 |
| `devices.kind='fit_ap'` 退出 | `NOT_STARTED` | `v2_integer_foundation.py:1375-1381` 仍允许该值。 |
| 普通设备 CRUD 排除 FIT-AP | `NOT_STARTED` | `register_device`/`save_device` 在 `:2527-2574` 接受 `fit_ap`。 |
| AC wireless 唯一写入口 | `IN_PROGRESS` | `ac_management_router.py:133-310,493-529` 有独立路由，但 V2 integer 写入口未封闭。 |
| Radio/WLAN 独立归属 | `NOT_STARTED` | 未发现 `fit_ap_radios`/`fit_ap_wlans` 生产实体表；当前存在 Radio/LLDP 读取路径。 |
| 四库 FIT-AP 统一类型引用 | `NOT_STARTED` | Tasks/History 仍有通用 `device_id`，当前 AP ID 仍是 `devices.device_id`。 |
| 新 Schema 初始化 | `NOT_STARTED` | 当前 fresh Schema 仍按混合 `devices` 模型创建。 |

## 3. 当前生产模型

```text
devices(device_id, name, kind including fit_ap, ...)
  ├── fit_ap_ac(fit_ap_id -> devices.device_id, ac_id -> devices.device_id)
  ├── fit_ap_optical_current(fit_ap_id, ...)
  ├── fit_ap_resource_current/facts(...)
  └── fit_ap_segments(fit_ap_id -> devices.device_id, ...)
```

证据：`src/netconsole/repositories/v2_integer_foundation.py:1139-1166,1228-1253,1375-1410,1754-1769`。

这不是独立实体表，而是普通设备主表上的一个 `kind` 分支和若干附表。

## 4. 实际消费者与边界问题

### 普通设备写入口

- `v2_integer_foundation.py:2527-2533` `register_device()` 直接向 `devices` 插入调用者给出的 `kind`。
- `v2_integer_foundation.py:2557-2574` `save_device()` 将 `fit_ap` 列入合法 kind。
- `v2_integer_foundation.py:2739-2756` `enroll_fit_ap()` 先检查 `devices.kind='fit_ap'`，再写 `fit_ap_ac`。
- `device_batch_import_export_router.py:15-20` 的导入 DTO 允许 `fit_ap`。
- `v2_persistent_device_batch.py:85-159` 批量组织和退役直接查询/更新 `devices`，并对关联 AP 做普通设备选择检查。

### 通用 Product Catalog

`src/netconsole/backend/v2_persistent_catalog.py:213-245` 的 `/api/v2/integer/catalog/devices` 允许 `kind=fit_ap`；同一 Catalog 的 archive/import 消费面继续把 AP 作为普通设备集合的一项。`v2_persistent_catalog_child.py:476` 通过 `fit_ap_ac` 查找 controller 关系，依赖的仍是 `devices` 主键。

### AC wireless 入口

`src/netconsole/backend/api/ac_management_router.py:133-310` 提供 AP 列表、详情、历史、Radio/LLDP/光衰；`:493-529` 提供刷新和删除。该入口是可复用的业务入口，但目前没有数据库表级边界阻止普通设备 API 处理同一 AP。

### 兼容/旧数据链

`src/netconsole/core/database.py:1378-1443,1703-1786,2197-2247` 仍有 `ac_fit_ap_*`、`fit_ap_lldp_*`、`ap_entities` 等以 `ap_uuid/ac_device_uuid` 为键的旧/兼容数据层。它们不能作为 fresh V2 `fit_ap_devices` 的实现证据，需由 ROG 明确“隔离、历史参考或退出”。

## 5. P0/P1 风险与验收

| ID | 级别 | 证据 | 风险 | 最小验收 |
| --- | --- | --- | --- | --- |
| FIT-AP-001 | P0 | `devices.kind`、`register_device`、batch import | 普通设备入口仍可创建/导入/退役 FIT-AP | 普通设备 CRUD/批量接口对 FIT-AP 明确拒绝；AC wireless 可幂等写入 `fit_ap_devices`。 |
| FIT-AP-002 | P0 | `fit_ap_ac` 与所有 `fit_ap_*` FK | 分表后旧 `fit_ap_id` 引用可能错绑 | 静态检查 + Product 负向测试 + 四库冷读证明实体类型和归属。 |
| FIT-AP-003 | P1 | AC router 与 generic Catalog 并存 | UI 路径分离但后端边界未封闭 | 通过普通设备 API 不能读写 AP；通过 AC 无线 API 能读写并显示 AP/Radio/WLAN。 |
| FIT-AP-004 | P1 | `fit_ap_resource_facts` 只含 `ac_id/address_id` | AC 执行主体与 FIT-AP 观测对象可能丢失显式绑定 | Facts/Current/History 同时回读 `ac_id`、`fit_ap_id`/typed entity、task/session/generation。 |
| FIT-AP-005 | P1 | UUID 兼容表仍存在 | 新旧身份链混用 | 明确旧表非 fresh Product runtime，测试禁止跨模型隐式合并。 |

## 6. 不应在本轮宣称的内容

- W329 分支 `178f991...` 只能标为 `PUSHED`，不是 `INTEGRATED`。
- `fit_ap_ac` 的存在不等于独立 FIT-AP 实体表。
- AP 列表/详情 API 的存在不等于普通设备 API 已拒绝 FIT-AP。
- `fit_ap_id` 是整数不等于其实体所有权已经独立。
