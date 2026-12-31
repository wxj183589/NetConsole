# W319｜FIT-AP 独立数据库实体 Schema 定稿

## 1. 基线与结论

- 当前主线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。
- W314–W318 分支：`cw/w314-w318-v2-data-architecture@2567dab5b56ea22057e2e671db7f268cc8844db9`。
- 本文件是独立化目标 Schema 定稿，**不是生产 Schema 变更**。
- 当前主线仍为 `devices.kind='fit_ap'` + `fit_ap_ac`，因此当前实现状态是 `NOT IMPLEMENTED`；以下模型需要 ROG 决策后实施。

## 2. 实体边界

普通设备表保留 AC，但不再容纳 FIT-AP：

```sql
CREATE TABLE devices (
    device_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(device_id > 0),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 255),
    kind TEXT NOT NULL CHECK(kind IN ('switch','ac','mr','other')),
    org_id INTEGER REFERENCES organizations(org_id),
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1))
) STRICT;

-- AC 是普通设备的类型断言，不是第二个 AC 身份。
CREATE TABLE ac_devices (
    ac_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
    CHECK(ac_id > 0)
) STRICT;
```

`ac_devices` 只用于让 FIT-AP 外键引用“已确认是 AC 的普通设备”。写入 `ac_devices` 时由同一 Static writer 验证 `devices.kind='ac'`；如采用 SQLite trigger，trigger 只做类型断言，不产生第二个 ID。

FIT-AP 使用独立主键和独立序列：

```sql
CREATE TABLE fit_aps (
    fit_ap_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(fit_ap_id > 0),
    ac_id INTEGER NOT NULL REFERENCES ac_devices(ac_id),
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 255),
    controller_ap_id TEXT,
    serial_number TEXT,
    chassis_mac TEXT,
    placement_id INTEGER,
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
    created_at_ns INTEGER NOT NULL CHECK(created_at_ns > 0),
    retired_at_ns INTEGER,
    CHECK(retired = 0 OR retired_at_ns IS NOT NULL)
) STRICT;
```

`fit_ap_id` 与 `device_id` 不共享实体表，也不把 AP 映射为普通设备 `kind`。AC 的 `ac_id` 是普通设备整数 ID 的外键；FIT-AP 的 `fit_ap_id` 是独立整数 ID。

## 3. Radio/WLAN 子资源

Radio/WLAN 是 Static 资源定义，当前状态和历史观测分别放入 Dynamic/History：

```sql
CREATE TABLE fit_ap_radios (
    radio_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(radio_id > 0),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id),
    radio_index INTEGER NOT NULL CHECK(radio_index >= 0),
    radio_key TEXT,
    bssid TEXT,
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
    UNIQUE(fit_ap_id, radio_index)
) STRICT;

CREATE TABLE fit_ap_wlans (
    wlan_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(wlan_id > 0),
    radio_id INTEGER NOT NULL REFERENCES fit_ap_radios(radio_id),
    wlan_key TEXT NOT NULL,
    ssid TEXT,
    vlan_id INTEGER,
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
    UNIQUE(radio_id, wlan_key)
) STRICT;
```

Radio/WLAN 发生重新编号时，不能复用旧资源的历史身份；如协议没有稳定资源 ID，应以 `(fit_ap_id, radio_index, observed evidence)` 形成受控资源核验，不用名称或 SSID 模糊合并。

## 4. AC 归属与替换历史

当前归属在 `fit_aps.ac_id`，归属历史单独记录，不能借 DHCP/address period 表达：

```sql
CREATE TABLE fit_ap_controller_assignments (
    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(assignment_id > 0),
    fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id),
    ac_id INTEGER NOT NULL REFERENCES ac_devices(ac_id),
    effective_from_ns INTEGER NOT NULL CHECK(effective_from_ns > 0),
    effective_until_ns INTEGER,
    evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256) = 64),
    CHECK(effective_until_ns IS NULL OR effective_until_ns > effective_from_ns)
) STRICT;

CREATE TABLE fit_ap_replacements (
    replacement_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(replacement_id > 0),
    predecessor_fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id),
    successor_fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id),
    placement_id INTEGER,
    evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256) = 64),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    CHECK(predecessor_fit_ap_id <> successor_fit_ap_id)
) STRICT;
```

活动归属不允许重叠由 Static writer 校验；如果数据库版本支持受控 trigger，可增加同 AP 不重叠约束。历史归属和替换记录不级联删除。

## 5. 发现证据与观测属性

IP、APID、MAC、序列号均是协议属性/核验依据，不是自动身份合并依据。每次 AC 盘点生成 Dynamic 观测和 Raw receipt：

```sql
CREATE TABLE fit_ap_observation_current (
    observation_id INTEGER PRIMARY KEY CHECK(observation_id > 0),
    fit_ap_id INTEGER NOT NULL CHECK(fit_ap_id > 0),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns > 0),
    observed_address TEXT,
    observed_ap_id TEXT,
    observed_serial TEXT,
    observed_mac TEXT,
    state_raw TEXT,
    evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256) = 64),
    UNIQUE(fit_ap_id, ac_id)
) STRICT;
```

该表只表示最新有效观测；完整历史事实放 History。`observed_address` 不参与主键、唯一身份或换机判断。

## 6. 约束与删除策略摘要

1. 普通 `devices` 不能插入 `fit_ap` kind。
2. `fit_aps.ac_id` 必须引用 `ac_devices`，由 writer 保证 AC 仍在役。
3. 普通设备 CRUD 不得访问 `fit_aps`。
4. AC 有在役 AP 时，AC 退役必须先处理 AP；禁止数据库级 cascade 删除 AP。
5. AP 消失只更新 Dynamic 状态为 `MISSING`/`UNKNOWN`，不自动 retired。
6. AP 恢复使用原 `fit_ap_id`；新 AP 换机分配新 ID。
7. Radio/WLAN 的 Static 退役不删除 History/Raw。
8. IP 改变只产生新的观察属性，不产生新身份。

## 7. 当前代码到目标结构的主要差异

当前 `v2_integer_foundation.py` 的 `devices`、`fit_ap_ac`、`fit_ap_segments`、`fit_ap_point_metadata`、assignment/MAC period 均以 `devices.device_id` 表达 AP；目标结构必须由独立 `fit_aps.fit_ap_id` 和 AP 专属写入口替代。该差异是公共 Schema 变更，交由 ROG 实施，不在本分支修改。
