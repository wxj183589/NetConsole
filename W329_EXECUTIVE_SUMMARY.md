# W329｜FIT-AP 独立分表改造前审计摘要

## 1. 审计结论

| 项目 | 状态 | 结论 |
| --- | --- | --- |
| 审计基线 | VERIFIED | GitHub `origin/nc-v2` 当前为 `9d2b3510358de1e63dd688dca97a763170a42bbb`；本分支从该 SHA 建立。 |
| FIT-AP 独立实体表 | FAIL | 当前生产 Schema 没有 `fit_ap_devices`；`devices.kind` 仍允许 `fit_ap`，`fit_ap_ac.fit_ap_id` 仍引用 `devices.device_id`。 |
| 普通设备/FIT-AP 产品边界 | PARTIAL | AC 无线 API 已有独立路径，但普通设备与 V2 Catalog 仍可通过通用设备模型接受、列举或传递 `fit_ap`。 |
| 四库身份一致性 | PARTIAL | V2 原生链路有整数 `fit_ap_id`、任务/会话/receipt 关联；但该整数的实体所有权仍是 `devices`，旧/兼容层还使用 `ap_uuid/ac_device_uuid`。 |
| Radio/WLAN 从属边界 | NOT VERIFIED | 当前主线存在 Radio/LLDP/光衰消费路径，但没有独立 `fit_ap_devices` 及明确的 Radio/WLAN 独立主表可核验。 |
| 简化架构可行性 | VERIFIED | 本轮未发现必须引入独立 CONTROL 签发服务、全局高水位、Anchor、Writer Fencing 或第二身份登记表才能完成“分表+边界”这一目标的代码硬约束。 |
| 生产实施条件 | BLOCKED | 需要先冻结最小 Schema/API/Typed Reference 合同；本轮未修改 Schema，也未执行数据库重建。 |

## 2. 关键事实

当前主线的 V2 integer foundation 在
`src/netconsole/repositories/v2_integer_foundation.py:1375-1410` 定义：

```sql
CREATE TABLE devices (... kind CHECK(kind IN ('switch','ac','fit_ap','mr','other')) ...);
CREATE TABLE fit_ap_ac (
    fit_ap_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    ac_id INTEGER NOT NULL REFERENCES devices(device_id)
);
```

对应的写入口仍然是普通设备写入口：

- `v2_integer_foundation.py:2527-2533` `register_device()` 接受任意 `kind`；
- `v2_integer_foundation.py:2557-2573` `save_device()` 显式允许 `fit_ap`；
- `v2_integer_foundation.py:2739-2756` `enroll_fit_ap()` 先要求 `devices.kind='fit_ap'`，再写 `fit_ap_ac`。

当前 `fit_ap_id` 相关附表也把 FIT-AP 当作 `devices.device_id`：

- `fit_ap_point_metadata`（`v2_integer_foundation.py:124-158`）；
- `fit_ap_optical_current` / periods（`1139-1166`）；
- `fit_ap_resource_current` / facts（`1228-1253`）；
- `fit_ap_segments` / assignment periods（`1407-1410`、`1761-1769`）。

这不是“表已经独立、只是名字不同”，而是 FIT-AP 实体主键的所有权仍在普通设备表。

## 3. 当前产品调用链

### V2 integer/Catalog 链

```text
Renderer Catalog / Device views
  -> /api/v2/integer/catalog/devices[?kind=fit_ap|inventory]
  -> backend/v2_persistent_catalog.py
  -> repositories/v2_integer_catalog.py
  -> devices + fit_ap_ac + fit_ap_* projections
  -> Catalog owner / task admission / Raw receipt / Facts / Current / History
```

证据：

- `src/netconsole/backend/v2_persistent_catalog.py:213-245` 设备列表允许 `kind=fit_ap`；
- `src/netconsole/backend/v2_persistent_catalog.py:352-379` 有 AC FIT-AP inventory 导出；
- `src/netconsole/backend/v2_persistent_catalog.py:484-523` AC 设备详情在 `inventory=true` 下内嵌 `fit_aps`；
- `src/netconsole/repositories/v2_integer_catalog.py:546-606` 通过 `fit_ap_ac` 与 `devices` 读取 AP inventory。

### AC wireless/兼容链

```text
Renderer AC Management
  -> /api/ac-management/aps, /aps/{ap_id}, /optical, /radios, /lldp, /history
  -> backend/api/ac_management_router.py
  -> AC Web service / AcRepository
  -> ac_fit_ap_resources / ac_fit_ap_* / ap_entities / fit_ap_* retention
  -> legacy/compat history and Raw locators
```

证据：

- `src/netconsole/backend/api/ac_management_router.py:133-310` 注册列表、详情、历史、Radio、LLDP、光衰路由；
- `src/netconsole/backend/api/ac_management_router.py:493-529` 注册 FIT-AP 刷新和删除动作；
- `src/netconsole/core/database.py:1378-1443` 的 `ac_fit_ap_optical` 仍以 `ac_device_uuid/ap_uuid` 为键；
- `src/netconsole/core/database.py:1703-1786` 的光衰/LLDP历史仍以 `ac_device_uuid/ap_uuid` 为键；
- `src/netconsole/core/database.py:2197-2247` 的 `ap_entities` 仍以 `ap_uuid` 为唯一实体键。

这两条链都属于当前仓库消费者；不能只改 V2 integer DDL 后就宣布边界完成。

## 4. W329-03 简化架构裁决

本轮采用用户明确的最小方案：

```text
devices                 普通设备及 AC；禁止 kind='fit_ap'
fit_ap_devices          FIT-AP 独立实体及 AC 归属
fit_ap_radios           FIT-AP Radio 子资源
fit_ap_wlans            FIT-AP WLAN 子资源（若当前业务需要持久化）
```

普通设备与 FIT-AP 各自使用本表整数主键；跨表引用必须带有明确实体类型/列名，禁止用裸整数猜测身份。AC 仍是 `devices.kind='ac'` 的普通设备，`fit_ap_devices.ac_id` 只能引用 AC。

本轮不推荐为完成这一产品边界再引入：

- 独立 CONTROL 签发服务；
- 全局高水位预留/烧号；
- Anchor 体系；
- 第二套 Writer Fencing；
- `entity_registry` 作为第三个身份主表。

这些机制可能服务于更宽的跨根恢复合同，但不是实体分表的必要条件。当前真正的硬约束是消费面广：约束必须从 Static DDL、Repository、Product API、Task target、Raw/Facts/Current/History 和 Renderer 一起迁移，而不是用复杂身份设施掩盖边界不清。

## 5. 风险裁决

### P0

1. **普通设备 CRUD 仍可承载 FIT-AP 实体**：`save_device()` 允许 `fit_ap`；批量导入 DTO 也允许 `kind='fit_ap'`（`src/netconsole/backend/api/device_batch_import_export_router.py:15-20`）。这会继续让普通设备入口有能力创建或导入 FIT-AP。
2. **裸整数身份跨实体复用风险**：`fit_ap_id` 现在就是 `devices.device_id`，分表后如果不迁移所有 typed references，Task/Current/History 可能把普通设备 ID 当 AP ID，导致错绑或历史污染。

### P1

1. `DeviceBatch`、Static export、machine transfer、replacement、segment、optical、controller history 等多处直接读取 `devices`/`fit_ap_ac`；影响矩阵见 `W329_DATABASE_SPLIT_IMPACT.md`。
2. AC wireless 兼容层的 `ap_uuid/ac_device_uuid` 数据模型与 integer V2 模型并存；必须定义隔离边界和退出条件，不能把 UUID 表直接当作新 `fit_ap_devices`。
3. 普通设备 API 与 FIT-AP API 的拒绝/允许规则目前主要依赖路由和调用方，数据库没有实体表级强制边界。

## 6. ROG 需要执行的最小切片

1. 冻结新 fresh-V2 Schema：`devices` 移除 `fit_ap`；新增 `fit_ap_devices`，并明确 AC FK、APID/MAC/serial 属性、retired/placement 状态。
2. 冻结 typed reference：Tasks、Session、Raw receipt、Facts、Current、History 至少包含 `entity_type` + 对应 ID，或使用分别命名的 `device_id` / `fit_ap_id`，禁止公共字段裸 `device_id` 承担两种含义。
3. 先迁移写入口：普通设备创建/编辑/导入/批量退役拒绝 FIT-AP；AC wireless discovery/refresh 成为 FIT-AP 唯一写入口。
4. 再迁移读取入口和消费者：Catalog inventory、optical、resource、controller history、Renderer 详情和任务中心。
5. 对旧 `core/database.py` UUID 表做显式“兼容/历史隔离”决策；本轮不建议把它混入 fresh-V2 四库。
6. 完成 Product 级负向测试后，才允许执行 `D:\NetConsoleData-dev-v2` 全新初始化；不迁移 V1 数据库。

## 7. 证据与范围边界

- 本轮未修改生产代码、测试、正式 Schema、数据库或 V1。
- 本轮未执行数据库重建。
- `pytest` 在当前环境不可用（`python` 导入结果为 `ModuleNotFoundError`），因此本报告只引用仓库中已有测试资产，不把它们写成“本轮通过”。
- 未进行 Electron、Windows 或真实设备验收；这些结论为 CODE/TEST-ASSET 级别，不是 PRODUCT/WINDOWS/FIELD 通过。
- 在当前 worktree 与 `/workspace/CW-review` 可见范围内未找到名为 D21 的独立文档/裁决文件；不把不可见 D21 当作当前代码证据。

**本轮总体状态：FAIL（用户要求的 FIT-AP 与普通设备彻底分离尚未实现）。**

