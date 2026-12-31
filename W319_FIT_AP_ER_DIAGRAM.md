# W319｜FIT-AP ER 图与关系说明

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。这是目标模型，不是当前主线实现图。

## 1. 逻辑 ER 图

```mermaid
erDiagram
    DEVICES ||--o| AC_DEVICES : "kind=ac"
    AC_DEVICES ||--o{ FIT_APS : manages
    FIT_APS ||--o{ FIT_AP_RADIOS : owns
    FIT_AP_RADIOS ||--o{ FIT_AP_WLANS : exposes
    FIT_APS ||--o{ FIT_AP_CONTROLLER_ASSIGNMENTS : has
    FIT_APS ||--o{ FIT_AP_REPLACEMENTS : predecessor
    FIT_APS ||--o{ FIT_AP_OBSERVATION_CURRENT : observed
    FIT_APS ||--o{ FIT_AP_POINT_METADATA : placement
    FIT_APS ||--o{ FIT_AP_OPTICAL_CURRENT : optical

    DEVICES {
      INTEGER device_id PK
      TEXT kind "switch/ac/mr/other"
      TEXT name
      INTEGER retired
    }
    AC_DEVICES {
      INTEGER ac_id PK,FK
    }
    FIT_APS {
      INTEGER fit_ap_id PK
      INTEGER ac_id FK
      TEXT display_name
      TEXT controller_ap_id
      TEXT serial_number
      TEXT chassis_mac
      INTEGER retired
    }
    FIT_AP_RADIOS {
      INTEGER radio_id PK
      INTEGER fit_ap_id FK
      INTEGER radio_index
    }
    FIT_AP_WLANS {
      INTEGER wlan_id PK
      INTEGER radio_id FK
      TEXT wlan_key
      TEXT ssid
    }
```

## 2. 关系语义

- `DEVICES` 是普通设备实体；AC 仍然是 `kind='ac'` 的普通设备。
- `AC_DEVICES` 是类型断言/外键锚点，不产生与 `device_id` 不同的 AC 身份。
- `FIT_APS` 是独立 AP 业务实体；`fit_ap_id` 不等于 `device_id`。
- `FIT_AP_RADIOS`、`FIT_AP_WLANS` 是 AP 从属资源，不得通过普通设备页创建。
- `FIT_AP_CONTROLLER_ASSIGNMENTS` 记录 AC 归属历史，不是 DHCP 地址历史。
- `FIT_AP_REPLACEMENTS` 记录显式换机证据；同一物理位置不等于同一 AP 身份。
- `FIT_AP_OBSERVATION_CURRENT` 是最新观测投影；Raw/Facts/History 另行绑定执行证据。

## 3. 不能出现的关系

```text
devices(device_id, kind='fit_ap')             禁止
fit_aps.fit_ap_id REFERENCES devices(...)     禁止
ordinary_device_api -> fit_aps                禁止
IP/address -> fit_ap_id                       禁止
name -> fit_ap_id                             禁止
```

## 4. 读写边界

| 业务动作 | 允许的实体 | 不允许的副作用 |
|---|---|---|
| 普通设备新建/编辑 | `devices`；AC 可进入 `ac_devices` 类型断言 | 不创建/编辑 `fit_aps` |
| AC 无线盘点 | `fit_aps`、Radio/WLAN、Dynamic observation | 不修改普通设备身份 |
| AP 换机 | 新建 `fit_aps` + replacement/assignment 证据 | 不复用 predecessor ID |
| AP 退役 | `fit_aps.retired=1` | 不删 Raw/History |
| AC 退役 | `devices.retired=1`，前置 AP reconciliation | 不级联删除 AP |
