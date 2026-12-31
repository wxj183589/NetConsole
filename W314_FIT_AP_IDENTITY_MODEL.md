# W314｜FIT-AP 身份模型

## 1. 身份原则

起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；完成前远端回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。增量回读未改变 FIT-AP Static 身份 DDL。本文件定义目标模型，不宣称主线已实现。

FIT-AP 是 AC 管理的无线从属资源，不是普通设备表的一种 `kind`。身份关系必须满足：

```text
site_id
  └─ AC(ac_id)
       └─ FIT-AP(fit_ap_id)
            ├─ Radio(radio_id)
            └─ WLAN(wlan_id)
```

身份不由以下字段决定：IP、管理地址、DHCP 租约、地址变更次数、名称、物理位置名称。

## 2. 身份字段分层

| 字段 | 层级 | 作用 | 是否稳定身份 |
|---|---|---|---|
| `site_id` | 局点 | 数据范围 | 是，范围键 |
| `ac_id` | Static | AC 业务身份 | 是 |
| `fit_ap_id` | Static | AP 业务身份 | 是 |
| `radio_id` | Static | AP 下的 Radio 资源身份 | 是，隶属 AP |
| `wlan_id` | Static | Radio 下的 WLAN 资源身份 | 是，隶属 Radio |
| `device_id` | 普通设备 | 普通设备身份 | 不可作为 FIT-AP 身份 |
| `address` / `observed_address` | Dynamic | 某次采集观察到的地址 | 否 |
| `serial` / `MAC` | Static/Raw/Facts | 核证和匹配辅助字段 | 不能单独自动替换 ID |
| `task_id/session_id/generation_id` | Tasks/Raw/Facts | 执行证据身份 | 不是设备身份 |

## 3. 事件规则

### 3.1 同一 AP 改 IP

输入：相同 `fit_ap_id`，新 AC 采集返回不同地址。

预期：

- Static AP 行不变。
- Dynamic 新增一条 observation，`observed_address` 更新为最新有效观测。
- Raw receipt、Facts、Current、History 均绑定同一 `fit_ap_id`。
- 不创建新 AP，不改变 AC 归属，不把旧地址当作当前地址。

### 3.2 不同 AP 使用相同 IP

输入：`fit_ap_id=101` 与 `fit_ap_id=202` 的观测地址相同。

预期：

- 两个 AP 仍然是两条身份。
- 当前数据和历史数据按 `fit_ap_id` 分离。
- UI 可显示地址冲突/不确定，但不得合并或互相覆盖。

### 3.3 AP 换机

输入：旧 AP 退役，新 AP 接管同一物理位置。

预期：

- 旧 `fit_ap_id` 标记 retired，历史证据保持可查。
- 新 AP 获得新 `fit_ap_id`。
- 物理位置/位置名称是显式继承字段或操作结果，不是身份继承。
- 新 AP 的首次 Raw/Facts/Current 不能写入旧 AP 身份。
- 缺少 predecessor 证据时状态为 `UNCONFIRMED`/等价未知，不自动继承。

### 3.4 AC 改派

AC 改派是关系变化，不是 IP 变化。只有 AC 无线管理操作并写入明确证据后，才允许更新 `fit_aps.ac_id` 或关系历史。普通设备管理的 `replace`、`change-primary-address` 不得改变 FIT-AP 归属。

## 4. 四库身份传播

```text
fit_ap_id + ac_id + site_id
      ↓
Task target / Session / Generation
      ↓
Raw receipt (identity tuple + source + generation)
      ↓
Facts (parsed observation, same identity tuple)
      ↓
Current (only valid latest observation)
      ↓
History (immutable fact + Raw locator + execution identity)
```

每一层必须拒绝：

- 缺失 `fit_ap_id` 的 FIT-AP事实伪装成 AC 资源事实；
- 仅凭 address/IP 查找 AP；
- 旧 generation 写入新 Current；
- 失败/取消/未知结果覆盖有效 Current；
- 历史记录只保存名称而不保存整数身份。

## 5. 当前主线差距

当前主线使用 `devices.device_id` 作为 AP ID，再用 `fit_ap_ac` 表建立 AC 关系；Renderer 通过 `kind !== 'fit_ap'` 过滤普通列表，后端也有专用 AC/FIT-AP 路由。这说明产品边界已有部分实现，但不满足目标实体边界。`W314_FIT_AP_DATABASE_SCHEMA.md` 给出无迁移新库的建议模型。

`fit_ap_assignment_periods`、`fit_ap_mac_periods` 和连接历史可以继续作为“归属/换机证据”，但必须在契约中明确：它们不是 DHCP 租约、不是 IP 身份、也不是地址生命周期的替代主键。

## 6. 验收不变量

1. `fit_ap_id` 在一个局点内唯一且为正整数。
2. 普通设备表查询永远不能返回 FIT-AP实体。
3. AP 资源查询必须同时带 `site_id/ac_id/fit_ap_id`，需要观测证据时再带 `source_id/generation_id/observed_at_ns/evidence`。
4. 同 IP 的两个 AP 不得共享 Current/Facts/History。
5. IP 改变不产生新 ID。
6. 退役不删除历史证据。
7. AP 更换没有可核证 predecessor 时不自动继承身份。
8. 任何跨库引用都要可从 Raw receipt 反查 Task/Session/Generation。

