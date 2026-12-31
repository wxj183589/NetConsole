# W326｜FIT-AP 独立模型实施前审查

状态：**PARTIAL**（独立模型设计结论明确；当前主线仍是混合实体实现）

## 1. 基线与审查范围

- 实际远端 `nc-v2` HEAD：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 只审查当前源码、当前 API 和当前静态 Schema；没有修改 Schema、数据库或生产代码。
- 对照 W314–W324 设计成果和 Dot D17–D19 的已知边界，但不把未合入分支的设计当作主线实现。

## 2. 当前主线事实

当前不是 FIT-AP 独立实体模型，而是“普通 `devices` 表 + FIT-AP 业务附表”的混合方案：

```sql
CREATE TABLE devices (
  device_id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('switch','ac','fit_ap','mr','other')),
  ...
);

CREATE TABLE fit_ap_ac (
  fit_ap_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
  ac_id INTEGER NOT NULL REFERENCES devices(device_id),
  CHECK(fit_ap_id <> ac_id)
);
```

证据：`src/netconsole/repositories/v2_integer_foundation.py:1375-1410`。

相关附表仍使用 `fit_ap_id`，但其身份最终来自 `devices.device_id`：

- `fit_ap_point_metadata`：124–158
- `fit_ap_optical_current`/periods：1139–1225
- `fit_ap_resource_current`/facts：1228–1248
- `fit_ap_segments`：1407–1410
- assignment/controller/MAC period tables：1752–1804、2326–2332、2739–2756

普通设备 Repository 仍接受 FIT-AP kind：

- `v2_integer_foundation.py:2527` `register_device`
- `v2_integer_foundation.py:2557-2573` `save_device` 的允许 kind 包含 `fit_ap`
- `v2_integer_foundation.py:2739-2756` `enroll_fit_ap` 再通过 `fit_ap_ac` 建立归属

Product 侧已有独立语义化 API 和 owner，但并不等同于独立数据库实体：

- `src/netconsole/backend/api/ac_management_router.py:115-350,465-520` 提供 AC/FIT-AP 入口和 FIT-AP delete/refresh action。
- `src/netconsole/backend/v2_persistent_catalog.py:221-301,487-520,1348-1352` 仍按 `fit_ap` kind 过滤和把 FIT-AP owner 安装到 Catalog scheduler。

当前主线没有 `managed_devices`、`fit_aps` 或 `entity_registry` 这三个独立实体表；搜索到的 `fit_ap_*` 表不能替代独立主表。

## 3. 唯一推荐方案

### 3.1 `managed_devices`：普通设备实体主表

用途：仅承载普通受管设备，包括 AC、交换机、MR、其他普通设备。

建议约束：

- `managed_device_id INTEGER PRIMARY KEY`，仅作为普通设备域身份。
- `kind CHECK(kind IN ('ac','switch','mr','other'))`，禁止 `fit_ap`。
- `site_id/org_id`、名称、退役标志和审计字段。
- 管理地址是观测/连接属性，不是跨域身份。
- 普通设备 API 的 create/update/delete/retire 只能接受该表身份。

### 3.2 `fit_aps`：FIT-AP 独立实体主表

用途：仅承载 AC 管理体系下的无线 AP 资源。

建议核心字段：

```text
fit_ap_id       INTEGER PRIMARY KEY AUTOINCREMENT
ac_id           INTEGER NOT NULL REFERENCES managed_devices(managed_device_id)
ap_id           TEXT NULL
mac             TEXT NULL
serial_number   TEXT NULL
display_name    TEXT NOT NULL
physical_location_id / location_name
retired        INTEGER NOT NULL DEFAULT 0
identity_state TEXT NOT NULL
first_seen_at / last_seen_at
```

要求：

- `ac_id` 必须指向 `managed_devices.kind='ac'`；SQLite 外键不能表达 kind 条件时，使用写入事务内的应用级校验/触发器。
- APID、MAC、序列号是核验属性，不是任意一个单独的全局身份替代品。
- IP 仅是当前 AC 盘点中的最新观测属性，不参与主键、换机继承或模糊合并。
- 同一 AC 下重复 `dis wlan ap all` 必须幂等；证据不足的候选进入 `identity_state=UNCONFIRMED/AMBIGUOUS`，不得自动合并。

### 3.3 `entity_registry`：可选的跨库引用索引，不是第二主表

若 ROG 需要统一 Raw/Facts/Tasks/History 的 typed reference，可引入：

```text
entity_ref_id INTEGER PRIMARY KEY
entity_kind  TEXT CHECK(entity_kind IN ('managed_device','fit_ap','...'))
entity_id    INTEGER NOT NULL
site_id      INTEGER NOT NULL
canonical_table TEXT NOT NULL
```

它只负责跨库引用类型和存在性检查，不能复制 AP 的名称、MAC、AC 归属、IP 或历史状态，也不能成为第三个身份主表。`entity_registry` 不应被用来把同一数值的普通 `device_id` 与 `fit_ap_id` 视作同一身份。

## 4. 身份与关系规则

| 情况 | 允许行为 | 禁止行为 |
|---|---|---|
| 同一 AP DHCP 改址 | 保持 `fit_ap_id`，更新 current observation | 以 IP 生成新身份或合并历史 |
| 不同 AP 复用同一 IP | 保持两个 `fit_ap_id`，按 AC 证据分开 | 以 IP 合并两个 AP |
| AP 更换但物理位置不变 | 新 AP 建新 `fit_ap_id`；位置关系可由业务显式继承 | 仅凭位置或 IP 继承旧身份 |
| 同 MAC 再次出现 | 只有序列号/APID/AC/时间等证据满足规则才复用；否则标记冲突 | 仅凭 MAC 无条件覆盖历史 |
| AC 更换 | 关闭旧归属 period，建立新 AC 归属/证据 | 直接更新当前 AC 并抹掉旧历史 |
| AC 删除/退役 | 阻止删除仍有 AP 从属的 AC，或先显式迁移/退役；历史保持可读 | cascade 删除 Raw/Facts/History |
| AP 消失 | 保留实体，更新 availability/last_seen，产生历史事件 | 删除实体或清空证据 |

## 5. Radio/WLAN 子资源

`fit_ap_radios(fit_ap_id, radio_key, ...)` 和 `fit_ap_wlans(fit_ap_id, wlan_key, ...)` 应分别建表，主键由 `fit_ap_id + controller-scoped key` 组成。它们的 current/facts/history 记录必须携带 `fit_ap_id`，并通过 receipt/task/generation 关联本次 AC 盘点。Radio/WLAN 不能使用普通设备 `device_id` 作为隐式替代身份。

## 6. 四库引用建议

| 库 | FIT-AP 关系 |
|---|---|
| Static | `fit_aps`、AC 从属、APID/MAC/serial、位置和 Radio/WLAN 静态关系 |
| Dynamic | 以 `fit_ap_id` 保存当前在线、最新光衰、当前 Radio/WLAN 和最新观测地址 |
| Tasks | target kind=`fit_ap`、target id=`fit_ap_id`、AC source、session/generation/owner |
| History | 不可变事实/事件、receipt/raw_ref、fit_ap_id、AC 归属 period；退役后仍可回放 |
| Raw | receipt 中显式携带 entity kind/id、AC、generation、source；原始文件不因身份不确定而丢失 |

跨 SQLite 文件没有数据库级外键，必须在应用层执行：存在性、类型、站点、AC 归属、generation 和 receipt 一致性校验，并提供启动时 integrity check。

## 7. 影响与风险

### P0/P1 设计风险

1. **P0 产品边界风险**：当前普通设备 Repository 可以注册/保存 `kind='fit_ap'`，无法从数据库层阻止普通设备 API 继续承担 FIT-AP 实体身份。
2. **P1 引用迁移风险**：大量 `fit_ap_id` 外键实际引用 `devices.device_id`；直接改表会影响 optical/resource/assignment/controller/MAC/segment/history 读写。
3. **P1 跨库风险**：Tasks/Raw/Facts/Current/History 需要从“整数值相同即可”切换为带 `entity_kind` 的 typed reference。
4. **P1 归属风险**：AC 替换、AP 消失/恢复、同名/同 MAC 冲突需要显式 period 和 identity state，不能靠当前 `fit_ap_ac` 单行覆盖。

### 可复用部分

- 现有 FIT-AP optical/resource/history 业务表和 Product API 业务语义可复用其解析与展示能力。
- `ProductFitApOpticalOwner`、AC inventory/refresh、Raw-first/receipt/generation 能力可保留，前提是 target identity 改为 typed FIT-AP。
- DHCP/IP 只保留为 observation，不需要引入租约周期或地址身份设计。

## 8. 迁移/实施前置条件（不在本轮执行）

1. ROG 确认 `managed_devices`、`fit_aps` 是否作为新 V2 fresh schema 的正式名称。
2. ROG 确认是否采用 `entity_registry`；若采用，明确其仅为 reference index。
3. 先冻结 typed identity contract，再改 Static/Tasks/History/Raw receipt 的引用。
4. 先收紧普通设备 API，拒绝 FIT-AP kind，再接入 AC wireless API。
5. 以全新 dev-v2 数据库初始化验证，不迁移 V1 数据库；不得在现有数据上做破坏性重建。

## 9. 验收条件

- 普通设备 schema 不再允许 `fit_ap` kind。
- `fit_aps.fit_ap_id` 是独立序列，且所有 FIT-AP 记录使用它。
- AC 外键只接受 AC 实体；一个 AC 可拥有多个 AP。
- 普通设备 API 对 FIT-AP create/update/delete/retire 全部拒绝。
- AC wireless API 能完成盘点、幂等更新、详情、光衰、Radio/WLAN、历史和证据回放。
- 同 IP、改址、换机、退役场景下四库 identity tuple 不混淆。
- Raw/Facts/Current/History 的 receipt/task/session/generation 均携带并校验 entity kind/id。
- 通过 Product、Electron、Windows 逐层验收；schema/unit 不能代替 Product/Electron。
