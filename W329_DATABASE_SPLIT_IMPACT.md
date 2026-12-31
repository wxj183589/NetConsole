# W329｜FIT-AP 独立分表影响矩阵

## 1. 目标边界

本报告按用户已确定的目标审计，不再讨论是否分表：

```text
devices            普通设备及 AC；kind 不得包含 fit_ap
fit_ap_devices     FIT-AP 独立实体；归属于 devices.kind='ac'
fit_ap_radios      FIT-AP Radio 子资源
fit_ap_wlans       FIT-AP WLAN 子资源
```

普通设备与 FIT-AP 使用各自表内整数主键。跨业务引用必须显式带类型（例如 `target_kind='fit_ap' + fit_ap_id`），或使用列名明确的 `device_id` / `fit_ap_id`；不能把相同数值的裸整数当成全局身份。

## 2. 当前 Schema 到目标 Schema

| 当前对象 | 当前身份/关系 | 目标对象 | 改造动作 | 风险 |
| --- | --- | --- | --- | --- |
| `devices` | `device_id`；`kind` 含 `fit_ap` | `devices` | 删除 `fit_ap` kind，只保留普通设备/AC/MR/交换机等允许类型 | 所有 `save_device/register_device` 及导入入口需要拒绝 AP。 |
| `fit_ap_ac` | `fit_ap_id -> devices.device_id`, `ac_id -> devices.device_id` | `fit_ap_devices.ac_id -> devices.device_id` | 关系从中间表收敛为 AP 主表归属；若要保留代次，增加独立 assignment/history 表 | 现有 assignment/controller history 外键需迁移。 |
| `fit_ap_point_metadata` | `fit_ap_id -> devices.device_id` | `fit_ap_devices` + `fit_ap_location` | AP 位置/物理名称属于 AP 业务属性；不放进普通设备表 | 位置与换机 predecessor/successor 规则需重新指向 AP。 |
| `fit_ap_optical_current` | `fit_ap_id` 无 FK，`ac_id` 为观测 AC | `fit_ap_optical_current.fit_ap_id -> fit_ap_devices` | 保留 receipt/task/session/generation，改 AP FK | 当前 orphan ID 可被错误解释。 |
| `fit_ap_resource_current/facts` | `ac_id` + JSON resources | `fit_ap_resource_current/facts` + AP child rows/typed payload | AC 盘点任务仍由 AC 执行；每个 AP 结果必须带 `fit_ap_id` | 仅有 JSON/AC ID 无法保证子实体一致性。 |
| `fit_ap_segments` / periods | `fit_ap_id -> devices.device_id` | `fit_ap_segments.fit_ap_id -> fit_ap_devices` | 迁移 FK 与唯一键 | 轨旁位置/历史回放会受影响。 |
| `management_addresses` | `device_id -> devices`，AP 地址也在此 | `fit_ap_device_addresses`（或明确的 AP address table） | AP 地址是观测/管理属性，不应靠普通设备地址表隐式表示 | DHCP 改址不是身份；但采集目标需要明确地址来源。 |
| `device_metadata` | `device_id -> devices` | 普通设备 metadata + `fit_ap_metadata` | AP MAC/serial/APID 等属性迁出普通 metadata | 现有 discovery/serial claim 逻辑需拆开。 |
| `fit_ap_assignment_periods` | `fit_ap_id -> fit_ap_ac` | `fit_ap_controller_periods` | 以 AP 主表为根；AC 变更保留 period | 旧 FK 和 current projection 需要同步。 |
| `fit_ap_controller_transitions` | AP ID 是 `devices.device_id` | 同名历史表，AP ID 改为 `fit_ap_devices.fit_ap_id` | 重建 fresh schema 时直接采用新 FK | 不能通过旧兼容 view 掩盖。 |
| `fit_ap_mac_periods` | AP ID 是普通设备 ID | AP identity periods | 保留 MAC 证据，根改为 AP 表 | 更换/退役测试需重写。 |

## 3. 代码影响矩阵

| 模块/文件 | 当前实现 | 目标实现 | 修改影响 | 风险 |
| --- | --- | --- | --- | --- |
| `v2_integer_foundation.py:1375-1410` | 混合 `devices` + `fit_ap_ac` | 分为 `devices` + `fit_ap_devices` | P0 Schema/初始化 | 最大影响面；需要 fresh DB，不做 V1 DB migration。 |
| `v2_integer_foundation.py:2527-2573` | 通用注册/保存允许 `fit_ap` | 普通入口拒绝 AP；新增/保留 AP 专用 write service | P0 Product boundary | 若只改 UI，内部 API 仍可越界。 |
| `v2_integer_foundation.py:2739-2756` | `enroll_fit_ap` 依赖 devices.kind | `register_fit_ap` 写 AP 表并校验 AC | P0 Repository | 现有测试 fixture 全部受影响。 |
| `v2_persistent_fit_ap_discovery.py:156-191` | discovery 创建 `devices` + relation + addresses | discovery upsert `fit_ap_devices`，地址作为 observation/managed endpoint | P0 | AP 重复发现、AC 重新关联、replacement 语义必须保留。 |
| `v2_persistent_fit_ap_assignment.py:53-80` | AP/AC 都从 devices 读回 | AP 从 `fit_ap_devices`，AC 从 `devices` | P1 | 需要同时验证 kind 和实体表存在。 |
| `v2_persistent_fit_ap_target.py:43-65` | `fit_ap_ac` + `devices` 校验 | typed AP/AC target 校验 | P1 | 任务 admission 不能因 ID 数值相同而错绑。 |
| `v2_persistent_fit_ap_optical.py:203-247` | optical 通过 `fit_ap_ac`、AP addresses、kind | AP FK + AC FK + address observation | P1 | Current 查询和 assignment period 需保持一致。 |
| `v2_persistent_fit_ap_resources.py:414-480` | history 查询 join `devices ap/ac` | AP/AC 分表 join | P1 | Raw receipt 和 facts 关联不能丢。 |
| `v2_persistent_fit_ap_controller_history.py:95-151` | controller history 以 devices join | AP join fit_ap_devices；AC join devices | P1 | 代次边界和退役历史需要保留。 |
| `v2_persistent_device_batch.py:27-159` | batch snapshot/retire 接受 AP kind | 普通 batch API 拒绝 AP；AC wireless 专用批处理 | P0 | 批量退役误伤风险。 |
| `v2_persistent_catalog.py:213-245,262-379` | Catalog list/archive/export 接受 `fit_ap` kind | 普通目录仅 devices；AP inventory 专用入口 | P1 | Renderer API 需要同步。 |
| `v2_integer_catalog.py:546-606` | `fit_ap_ac JOIN devices` | `fit_ap_devices` + typed query | P1 | inventory/detail pagination 与 cursor。 |
| `core/database.py:1378-2247` | UUID/AP entity/retention 旧模型 | 明确兼容隔离或迁为独立 AP consumer | P0/P1 decision | 不能直接删；需确认是否仍是正式 V2 Product 运行依赖。 |
| `backend/api/ac_management_router.py:133-310,493-529` | AP 专用路由已存在 | 保留路由边界，替换 service/repository root | P1 | API contract 可保持，内部 ID 语义要明确。 |
| `apps/desktop_renderer/src/api/acManagement.ts` 等 | AP 专用 API 消费 | 保留专用 API；删除普通设备 AP 操作 | P1 | 需保证页面不靠临时 ordinary console 绕过。 |

## 4. 字段归属建议

### 应进入 `devices`

- `device_id`
- `name`
- `kind`（禁止 `fit_ap`）
- `org_id`
- `retired`
- AC 自身管理地址、厂商、型号、序列号等普通设备属性

### 应进入 `fit_ap_devices`

- `fit_ap_id`
- `ac_id`
- AP 显示名/业务 APID
- MAC、序列号及核证状态
- 物理位置/位置名称/站点/区间关系
- retired/online identity state（静态身份与生命周期，不是瞬时 Current）
- predecessor/successor 关系或 replacement reference
- 最后核证的来源类型/证据引用（如合同要求）

### 应进入 `fit_ap_radios` / `fit_ap_wlans`

- `fit_ap_id`
- controller-scoped radio/WLAN key
- 资源名称、频段、信道、状态、配置版本等静态/当前字段

### 不应进入 FIT-AP 主表

- 每次采集的最新光衰值：进入 Dynamic Current，并带 task/session/generation/receipt。
- 历史光衰/在线/Radio/WLAN 事件：进入 History。
- 原始命令与报文：进入 Raw，AP typed reference 只作为 receipt 元数据。
- DHCP 租约周期：不是身份设计重点；IP 是观测/管理地址属性。

## 5. 删除/退役行为

1. 删除普通设备时，若其 `kind='ac'` 且有 `fit_ap_devices.ac_id`，必须拒绝或进入显式 AC 退役流程，不允许产生孤儿 AP。
2. 普通设备批量退役不得接收 `fit_ap_id`；即使调用方提交同数值，也必须因类型/表不匹配拒绝。
3. FIT-AP 退役应保留 Static identity 和 History/Raw，禁止物理删除历史证据；主表可以标记 retired。
4. AP 消失只更新 Current/availability，不自动删除 `fit_ap_devices`。
5. AP 更换应创建新 `fit_ap_id`；位置可以显式继承，但不得仅凭 IP/name 自动复用旧身份。
6. AC 更换要写新的 controller period；旧 AC 归属历史可读，新采集只接受当前有效 AC。

## 6. 不需要的复杂基础设施

本分表目标不要求新增：

- `resource_identities` 第三主表；
- `entity_registry` 第三身份权威；
- 独立 CONTROL 服务/最新头；
- 全局高水位预留/烧号；
- 为 AP 表专门创建第二套 Writer Fencing。

真实的最小硬约束是：

- SQLite 的表级 FK/UNIQUE/CHECK；
- 写事务中的 AP/AC 类型校验；
- Tasks/Raw/Facts/Current/History 的显式 typed reference；
- 现有产品 Writer/collection lifecycle 的 receipt/任务一致性。

## 7. 实施顺序

1. Fresh Schema DDL 和初始化测试；不迁移 V1 数据库。
2. AP/AC Repository 与 discovery 写入口。
3. ordinary Device API 负向拒绝 + AP 专用 API。
4. Catalog inventory/optical/resource/history 查询。
5. Tasks/Raw/Facts/Current/History typed references。
6. Renderer API/页面/Task Center。
7. Product 级同 ID、同 IP、AP 替换、AC 退役和历史回放测试。
8. 再做 Windows/Electron 验收。

