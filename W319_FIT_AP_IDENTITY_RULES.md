# W319｜FIT-AP 身份规则定稿

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

## 1. 稳定身份

| 字段 | 角色 | 规则 |
|---|---|---|
| `site_id` | 局点范围 | 所有查询和写入的第一范围键 |
| `ac_id` | AC 普通设备 ID | `devices.kind='ac'`，作为 FIT-AP 归属外键 |
| `fit_ap_id` | FIT-AP 独立 ID | 独立正整数主键；永不与 `device_id` 互换 |
| `radio_id` | Radio 子资源 ID | 隶属唯一 `fit_ap_id` |
| `wlan_id` | WLAN 子资源 ID | 隶属唯一 `radio_id` |
| `task_id/session_id/generation_id` | 执行证据身份 | 不能替代设备身份 |

## 2. APID、MAC、序列号和名称

- `controller_ap_id` 是 AC 报告的 APID 原文/规范化属性；作用域至少是 `(site_id, ac_id)`，不作为全局 V2 主键。
- `chassis_mac` 是核验属性。新发现若 MAC 与一个在役 AP 冲突，必须返回 `AMBIGUOUS`/`UNCONFIRMED`，不能自动把新报告合并到旧 ID。
- `serial_number` 是核验属性。名称与序列号不一致时拒绝自动注册或标为冲突。
- `display_name` 仅展示字段，不能作为身份键；同名 AP 可以同时存在，必须靠 APID/序列号/MAC 和 Raw 证据区分。
- 任何属性都必须保存来源、观察时间和 evidence hash；没有完整证据的属性不能升级为稳定身份。

## 3. 盘点幂等算法

一次 `dis wlan ap all` 盘点在同一 AC、同一 Task/Session/Generation 下按以下顺序处理：

1. 校验 Raw receipt 完整、AC 身份和 generation。
2. 用 `(ac_id, controller_ap_id)` 查找唯一在役 AP；若无，再用**同时匹配且证据唯一**的序列号/MAC候选。
3. 只有唯一候选且原始证据一致时，复用现有 `fit_ap_id`。
4. 完整相同的重复盘点只更新 observation/current，不创建第二行。
5. 同名不同证据、同 MAC 不同序列号、同 APID 多行或跨 AC 冲突，均不自动合并。
6. 无法核证的记录保存在 Raw/Facts 的 `UNCONFIRMED`/`AMBIGUOUS` 结果中，等待 AC 无线管理显式确认。
7. 新 AP 只有在身份核验和 AC 归属确认完成后才写入 Static `fit_aps`。

## 4. IP/DHCP 规则

- IP 是每次 AC 采集得到的最新观测属性。
- 同一 AP 改 IP：保留 `fit_ap_id`，只更新 observation/current；不创建 DHCP lease 表，不用地址周期形成身份。
- 两个 AP 使用相同 IP：各自保留不同 `fit_ap_id`；查询必须按 AP ID 隔离。
- 设备更换：新 AP 获得新 ID；物理位置继承需显式证据，不以同 IP、同名或同 AC 自动推断。

## 5. AC 更换和归属重建

1. 从旧 AC 读取当前 AP 清单和 Raw 证据。
2. 从新 AC 读取清单和 Raw 证据。
3. 只在同一 AP 的核验属性和证据满足产品规则时，创建新的 `fit_ap_controller_assignments` 记录。
4. `fit_ap_id` 不变表示同一 AP 改由另一 AC 管理；新硬件则新建 `fit_ap_id` 并记录 replacement。
5. 任一不确定条件均返回 `UNCONFIRMED`，不改变当前 Static 归属。

## 6. 消失与恢复

- 一次盘点未发现 AP：不删除、不退役；Dynamic 只在失败/有效缺失契约允许时更新为 `MISSING`/`UNKNOWN`。
- 连续缺失阈值若由产品定义，必须是显式业务策略，不能由数据库 writer 自行决定。
- 之后再次发现且身份可核验：恢复原 ID；若不能核验，保留旧 AP 和新未确认观察，不覆盖旧 Current。
