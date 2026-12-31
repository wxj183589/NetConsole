# W319｜FIT-AP 约束、索引与删除策略

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。以下是新库目标，不是当前主线已存在的 DDL。

## 1. 必要约束

| 对象 | 约束 | 目的 |
|---|---|---|
| `devices.kind` | 不含 `fit_ap` | 结构上隔离普通设备 |
| `ac_devices.ac_id` | PK/FK `devices.device_id` | AC 仍是普通设备，但可被 AP 外键安全引用 |
| `fit_aps.fit_ap_id` | 独立 `INTEGER PRIMARY KEY AUTOINCREMENT` | AP 独立身份 |
| `fit_aps.ac_id` | FK `ac_devices.ac_id` | AP 必须归属 AC |
| `fit_ap_radios` | FK `fit_aps`, `UNIQUE(fit_ap_id,radio_index)` | Radio 不跨 AP 冲突 |
| `fit_ap_wlans` | FK `fit_ap_radios`, `UNIQUE(radio_id,wlan_key)` | WLAN 不跨 Radio 冲突 |
| assignment | 同 AP 归属时段不可重叠 | 防止双 AC 同时成为权威归属 |
| replacement | predecessor != successor | 防止自替换 |
| Raw/Facts | evidence SHA-256 长度 64 | 可追溯证据绑定 |

## 2. 推荐索引

```sql
CREATE INDEX fit_aps_by_ac_active
  ON fit_aps(ac_id, retired, fit_ap_id);
CREATE INDEX fit_aps_by_placement_active
  ON fit_aps(placement_id, retired, fit_ap_id);
CREATE INDEX fit_aps_by_serial
  ON fit_aps(serial_number) WHERE serial_number IS NOT NULL;
CREATE INDEX fit_aps_by_mac
  ON fit_aps(chassis_mac) WHERE chassis_mac IS NOT NULL;
CREATE INDEX fit_ap_radios_by_ap
  ON fit_ap_radios(fit_ap_id, retired, radio_index);
CREATE INDEX fit_ap_wlans_by_radio
  ON fit_ap_wlans(radio_id, retired, wlan_id);
CREATE INDEX fit_ap_observation_by_ap_time
  ON fit_ap_observation_current(fit_ap_id, observed_at_ns DESC);
CREATE INDEX fit_ap_assignment_by_ap_time
  ON fit_ap_controller_assignments(fit_ap_id, effective_from_ns DESC);
```

不对名称/IP建立身份唯一约束。若 ROG确认 APID 在 AC 内稳定，可增加活动范围的 partial unique index：

```sql
CREATE UNIQUE INDEX fit_aps_active_controller_ap_id
  ON fit_aps(ac_id, controller_ap_id)
  WHERE retired=0 AND controller_ap_id IS NOT NULL;
```

MAC/序列号不直接作为全局唯一主键；冲突必须进入核验流程，不能因为索引冲突而静默合并。

## 3. 外键与跨库边界

- Static 内部 FK 可启用 `PRAGMA foreign_keys=ON`。
- Dynamic/Tasks/History 是独立 SQLite 文件，不能声明跨文件 FK。
- 跨库引用使用 `site_id/ac_id/fit_ap_id/task_id/session_id/generation_id/evidence_sha256` 元组，由 Product writer 和读回校验器检查。
- History/Raw 永不通过 `ON DELETE CASCADE` 被 Static 删除。

## 4. 删除与退役

### 普通设备

普通设备删除 API 只允许软退役 `devices.retired=1`。如果是 AC 且存在活动 `fit_aps`，返回 `409 AC_HAS_FIT_AP_DEPENDENTS`；必须先在 AC 无线入口处理从属资源。

### FIT-AP

FIT-AP 默认只软退役。允许硬删除的唯一条件是：从未有 Tasks、Raw、Facts、Current、History、Radio/WLAN 或 assignment/replacement 证据；需要独立维护命令和人工确认。普通设备 API 永远没有硬删除 AP 权限。

### Radio/WLAN

资源定义可以软退役或新建后继资源；历史观测保留，不级联删除。
