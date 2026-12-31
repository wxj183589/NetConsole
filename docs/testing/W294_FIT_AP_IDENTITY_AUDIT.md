# W294｜FIT-AP 身份与 DHCP 审计

## 结论

**状态：PARTIAL。** 本报告绑定当前远端 `nc-v2` 基线 `722534c1c46fdf6fe509d28e29c75e8b53eadbf4`。当前 V2 源码已经把整数 `device_id`、`management_addresses.address_id`、MAC/序列号物理证据、AC 归属、地址周期和显式设备替换分开建模；源码没有把 IP 相等直接当作身份相等。仓库内有较完整的合成 Product 回归，但本轮没有访问真实 Windows 数据或真实 DHCP 变更样本，因此不能把现场身份连续性标记为 VERIFIED。最新车辆质量提交只强化了已接纳分配在跨源读取和导出时的漂移校验，不改变 FIT-AP 身份规则，已纳入增量核对。

## 身份分层与调用关系

### 1. 正式设备身份

- `src/netconsole/core/v2_integer_identity.py:1-28` 对 V2 wire ID 做正整数校验和安全编码；`device_id` 是 SQLite 整数身份，超出 JavaScript 安全整数时以十进制字符串传输。
- `src/netconsole/core/v2_identity_contract.py:44-76` 的 `DeviceKey` 需要 `site_id + device_id`；`LocalDeviceBinding` 还要求 authority/incarnation/domain/local_id，不能用网络地址替代设备身份。
- `src/netconsole/core/v2_identity_mapping.py:41-117` 的 `EndpointBinding` 明确保存地址和有效期；`resolve_registered_endpoint` 的文档和实现均写明“never infer from IP”，只有已登记且在有效期内的 binding 才能返回 REGISTERED。

### 2. 管理地址身份

`management_addresses` 以独立 `address_id` 绑定 `device_id + role + address`，地址角色变化和地址替换由周期表记录。地址变更不是新设备注册：`change_management_address` 在 `src/netconsole/repositories/v2_persistent_management_address.py:470-556` 校验当前 `device_id/address_id/role/address`，关闭旧周期、创建 successor address，并继续使用原 `device_id`。

### 3. FIT-AP 物理证据

`src/netconsole/services/ac/fit_ap_resource_identity.py:27-123` 以 AC scope 内的 MAC 或序列号作为强 token；同名但没有强 token 的弱行只有在存在唯一强候选且 APID 相容时才可并入。相同 AC 下同一序列号的多 MAC、同一 MAC 的不同序列号都产生冲突而不覆盖原行。

`src/netconsole/backend/v2_persistent_fit_ap_discovery.py:82-99,102-176` 的登记流程要求 AC 原始盘点中名称、序列号、APID 唯一匹配，并要求地址报告中的名称、MAC、IP 唯一相互匹配。IP 是本次观察/管理端点证据，不是跨观察的主身份。

## DHCP 改址、换机、退役和历史

### 同一设备改 IP

正式入口是 `POST /api/v2/integer/catalog/ac-fit-ap-resources/change-address`，安装在 `v2_persistent_fit_ap_discovery.py:272` 以下。`_change_fit_ap_address` 在 `v2_persistent_fit_ap_discovery.py:179-269` 复核当前 AC 快照、AC Raw/Facts、FIT-AP `device_id`、原 `address_id`、MAC period 和序列号，再调用 `change_management_address`。预期结果是：

- `device_id` 不变；
- 旧 `address_id` 保留关闭周期；
- 新地址有新的 `address_id`/周期；
- 后续 Current/History 以设备和地址身份共同绑定；
- 原 Raw receipt 不被地址文字替换覆盖。

### 不同设备使用同一个 IP

`v2_persistent_fit_ap_discovery.py:46-57` 的 `_require_unclaimed_installation` 检查 active management address 的 IP 冲突以及同 AC 同名 AP；`register_discovered_fit_ap` 在 `:171-183` 通过该检查后才插入新整数设备。因而同一活动 IP 不应被静默分配给第二个设备。若现场出现地址复用，必须先关闭旧地址周期并按显式身份流程登记，不可凭 IP 合并。

### 设备替换

`src/netconsole/repositories/v2_persistent_fit_ap_discovery.py:60-94` 要求前设备：属于同一 AC、已退役、无 successor、具有唯一 USER_CONFIRMED 序列号和已闭合 MAC period；新观察必须有不同序列号和不同 MAC，且 MAC 未被别的设备占用。`register_discovered_fit_ap:156-196` 插入新的 `device_id`，写入 `device_replacements(old_device_id,new_device_id)`，并调用 `_inherit_fit_ap_placement` 继承 segments 和点位元数据；它不转移旧设备的 Raw/Facts/History 身份。

### 退役与历史

`src/netconsole/repositories/v2_persistent_device_replacement.py:13-17,44-115` 对普通设备的 replacement 也要求 exact retired device、exact current management address binding，并拒绝将 FIT-AP 走普通 replacement（FIT-AP 由 AC discovery 管理）。FIT-AP History 查询 `src/netconsole/repositories/v2_persistent_fit_ap_resources.py:400-498` 以 assignment period、`observed_at_ns`、task/session、Raw receipt 和 Fact/Current 对应关系读取，不用 IP 作为历史主键。

## 代码/测试矩阵

| 规则 | V2 代码证据 | 现有测试资产 | 本轮状态 |
|---|---|---|---|
| 整数设备身份与 wire 编码 | `core/v2_integer_identity.py`; `core/v2_identity_contract.py` | `tests/test_v2_identity_mapping.py` | CODE VERIFIED；测试未执行 |
| IP 不是注册身份 | `core/v2_identity_mapping.py:80-117` | `tests/test_v2_identity_mapping.py`、Product target tests | CODE VERIFIED；需真实样本 |
| 同设备 DHCP 改址 | `v2_persistent_management_address.py:470-556` | `tests/test_v2_fit_ap_dhcp_publication_recovery.py:108-151`; `tests/test_v2_fit_ap_retired_dhcp_replay.py:104-123` | CODE/fixture VERIFIED；本轮未执行 |
| 同 IP 不静默合并 | `v2_persistent_fit_ap_discovery.py:46-57,171-183` | `tests/test_v2_persistent_fit_ap_resources.py:221-239`、`tests/test_v2_fit_ap_assignment.py` | CODE VERIFIED；没有真实并发 DHCP 样本 |
| MAC/序列号冲突 | `services/ac/fit_ap_resource_identity.py:115-123` | `tests/test_fit_ap_identity_reconciliation.py:135-209` | CODE VERIFIED；未运行 |
| 显式换机、退役、点位继承 | `v2_persistent_fit_ap_discovery.py:60-94,104-115,156-196` | `tests/test_v2_fit_ap_retired_dhcp_replay.py:123-227`; `tests/test_v2_fit_ap_assignment.py` | CODE/合成链 VERIFIED；无现场证据 |
| Current/History 与 Raw receipt 绑定 | `v2_persistent_fit_ap_resources.py:96-166,451-498` | `tests/test_v2_persistent_fit_ap_resources.py`、`tests/test_v2_fit_ap_retired_dhcp_replay.py:179-227` | CODE VERIFIED；执行 BLOCKED |

## 需要继续核证的边界

1. **真实 DHCP churn：NOT VERIFIED。** 需要同一物理 AP 在多个接收地址之间切换的脱敏序列，核对每次 Raw receipt、Current 的 `device_id/address_id/observed_at_ns` 和 History period。
2. **地址复用时序：NOT VERIFIED。** 需要旧 AP 关闭周期、新 AP 使用相同 IP、两次 AC 观察交错的样本，验证系统不会因为同一 IP 直接复用旧身份。
3. **弱身份行的现场风险：PARTIAL。** `coalesce_fit_ap_resource_rows` 对没有 MAC/序列号的同名弱行有唯一候选合并规则；代码注释明确避免把同名硬件替换合并，但应以真实 AC 输出确认 APID 和名称字段在现场是否足够区分。
4. **MAC/序列号质量：NOT VERIFIED。** 需要核对 H3C 输出中 MAC 类型、序列号占位符和序列号变化是否符合 `fit_ap_serial_identity_key`/`require_fit_ap_mac` 的实际输入约束。
5. **Windows/现场：NOT VERIFIED。** Linux 合成测试不能代替 DHCP、AC 采集和真实设备替换验收。

## 修复建议

当前没有足够证据要求生产代码修改。建议 ROG/阿叮 Dot 先提供一份脱敏 G1 数据包，至少含设备整数 ID 映射、AC Raw receipt、观察时间、IP、MAC、序列号、APID、物理位置名称和退役/替换操作记录。若样本证明某个消费者仍以 IP 作主键，再单独提交产品层修复；在此之前不要改变已有的显式替换约束。

