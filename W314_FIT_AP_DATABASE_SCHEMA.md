# W314｜FIT-AP 独立数据库模型设计

## 1. 结论与范围

- 起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；完成前远端回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。增量提交未改变 Static DDL；结论适用于结束 SHA 的已核对结构。
- 本文件是**新 V2 数据库的设计建议**，不是当前主线 Schema 的修改记录。
- 状态：`PARTIAL`。当前产品已经有 FIT-AP 专用 Current/Facts/光衰表和 AC 资源 API，但 Static 身份仍混在 `devices` 表中；未满足“FIT-AP 是独立实体、不能用 `device_type=FIT_AP` 混用”的要求。
- 本轮没有修改生产代码、Schema、数据库或 V1 数据。

## 2. 当前主线证据与差异

当前实现位于：

- `src/netconsole/repositories/v2_integer_foundation.py`：Static 创建 `devices`、`management_addresses`、`fit_ap_ac`、`fit_ap_segments`；其中 `devices.kind` 允许 `fit_ap`，`fit_ap_ac.fit_ap_id` 仍引用 `devices.device_id`。
- 同文件：Dynamic 创建 `fit_ap_optical_current`、`fit_ap_resource_current`、`fit_ap_resource_facts`。
- `src/netconsole/backend/v2_persistent_fit_ap_resources.py`：正式 AC/FIT-AP 读取和历史入口使用 `ac_id/address_id/fit_ap_id`。
- `src/netconsole/backend/v2_persistent_fit_ap_discovery.py`、`src/netconsole/repositories/v2_persistent_fit_ap_target.py`：FIT-AP 发现、AC 归属、替换和整数 ID 逻辑。
- `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.vue`：普通设备视图对 `kind === 'fit_ap'` 做前端过滤；这只能形成 UI 边界，不能替代数据库实体边界。

因此当前主线的真实状态是：

| 方面 | 当前主线 | 新设计要求 | 结论 |
|---|---|---|---|
| FIT-AP 独立资源事实 | 有专用表 | 保留 | `CODE VERIFIED` |
| FIT-AP 独立身份表 | 无，复用 `devices` | 必须有 `fit_aps` | `NOT IMPLEMENTED` |
| AC 一对多关系 | `fit_ap_ac`，两端均是 devices | AP 端改为 `fit_aps` | `PARTIAL` |
| 普通设备 API 隔离 | 主要依靠路由校验/前端过滤 | 结构上不能命中 AP 表 | `PARTIAL` |
| DHCP/IP 身份语义 | 代码有 address/assignment/MAC period | IP 仅为最新观测属性 | `CONTRACT GAP` |

## 3. 建议的 Static 实体模型

下面是逻辑模型；最终 SQL 由 ROG 根据公共 Schema 版本策略落地。

```sql
-- 普通网络设备，不允许出现 FIT_AP 行
managed_devices(
  device_id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('switch','ac','mr','other')),
  org_id INTEGER NULL,
  retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1))
)

acs(
  ac_id INTEGER PRIMARY KEY,
  device_id INTEGER NOT NULL UNIQUE REFERENCES managed_devices(device_id),
  -- AC 的产品属性，不把 AP 作为设备类型塞回 managed_devices
  management_profile TEXT NULL
)

fit_aps(
  fit_ap_id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  ac_id INTEGER NOT NULL REFERENCES acs(ac_id),
  org_id INTEGER NULL,
  placement_id INTEGER NULL,
  serial TEXT NULL,
  chassis_mac TEXT NULL,
  retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
  UNIQUE(ac_id, name)
)

fit_ap_radios(
  radio_id INTEGER PRIMARY KEY,
  fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id),
  radio_index INTEGER NOT NULL CHECK(radio_index >= 0),
  bssid TEXT NULL,
  UNIQUE(fit_ap_id, radio_index)
)

fit_ap_wlans(
  wlan_id INTEGER PRIMARY KEY,
  radio_id INTEGER NOT NULL REFERENCES fit_ap_radios(radio_id),
  wlan_key TEXT NOT NULL,
  ssid TEXT NULL,
  vlan_id INTEGER NULL,
  UNIQUE(radio_id, wlan_key)
)
```

### 3.1 关系和删除策略

1. `managed_devices` 只容纳普通设备和 AC/MR；不能插入 `fit_ap` kind。
2. `acs` 是 AC 业务实体；`fit_aps.ac_id` 是 AP 的稳定 AC 归属。
3. `fit_ap_radios` 和 `fit_ap_wlans` 仅能从 AP 向下级联到其资源定义；资源历史不能随实体删除而级联删除。
4. AC 有在役 FIT-AP 时，普通删除必须 `RESTRICT`；产品只能先执行明确的 AP 退役/改派，再退役 AC。
5. AP 退役采用软退役；历史、Raw 和事实仍可读。硬删除只允许对从未产生 Raw/Facts/History 的错误初始化记录，并需独立维护命令授权。
6. AP 更换是新 `fit_ap_id` 的新实体，不能因为物理位置、名称或 IP 相同而复用旧 ID；位置关系单独记录继承事实。

## 4. 观测表：IP 不是身份

FIT-AP 每次由 AC 的 `dis wlan ap all` 或等价采集获得最新观测。建议把以下字段放入 Dynamic 的观测事实，而不是 Static 身份表：

```sql
fit_ap_observations(
  observation_id INTEGER PRIMARY KEY,
  fit_ap_id INTEGER NOT NULL,
  ac_id INTEGER NOT NULL,
  source_id INTEGER NOT NULL,
  generation_id INTEGER NOT NULL,
  task_id INTEGER NOT NULL,
  session_id INTEGER NOT NULL,
  observed_at_ns INTEGER NOT NULL,
  observed_address TEXT NULL,
  serial_observed TEXT NULL,
  chassis_mac_observed TEXT NULL,
  state_raw TEXT NULL,
  evidence TEXT NOT NULL
)
```

约束：

- `observed_address` 可变化、可缺失、可被不同 AP 复用；它不能作为主键、唯一身份或换机判断。
- 同一 AP 改 IP：同一 `fit_ap_id`，新增观测即可。
- 不同 AP 使用相同 IP：两条不同 `fit_ap_id` 观测，不能合并。
- 换机：新 AP 新 ID；AC 归属和物理位置继承必须由明确操作/现场证据确认，不能由 IP 推断。
- 需要保存 MAC/序列号时，它们是辅助核证字段，不是允许把历史 ID 自动合并的理由。

## 5. 约束、索引和身份分配

- 所有 ID 均为 SQLite `INTEGER` 正整数；不能使用旧 UUID 作为 V2 身份。
- `fit_ap_id` 使用独立序列/ID 分配器，与 `device_id` 不共享序列空间或实体表。
- 推荐索引：`fit_aps(ac_id, retired, fit_ap_id)`、`fit_aps(placement_id, retired)`、`fit_ap_radios(fit_ap_id, radio_index)`、`fit_ap_wlans(radio_id)`、Dynamic 观测 `(fit_ap_id, observed_at_ns DESC)`。
- 不把 `name`、IP、MAC、serial 设为稳定主键。可对活动记录做可解释的唯一约束，但要允许历史退役记录保留。
- 四个 SQLite 文件不能用跨文件 SQLite 外键；跨库引用必须使用同名正整数和写入边界校验，见 `W314_FOUR_STORE_REFERENCE_DESIGN.md`。

## 6. ROG 决策项

1. 采用新 `fit_aps` 表并清除正式新库中的 `devices.kind='fit_ap'`。
2. 将现有 `fit_ap_assignment_periods`、`fit_ap_mac_periods` 的语义限定为 AC 归属/换机证据，还是从新模型移除；不得把它们演化为 DHCP 租约系统。
3. 确认 Radio/WLAN 的事实是 Static 资源定义、Dynamic 当前观测，还是两层分别存储。
4. 为普通设备批量写入口和 AC 无线写入口提供不可绕过的后端边界。

