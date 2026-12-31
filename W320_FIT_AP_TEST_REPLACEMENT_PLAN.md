# W320｜FIT-AP 测试替换计划

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。本文件只规划测试，不声称测试已执行。

## 1. 现有测试资产

| 测试 | 当前覆盖 | 独立化后的处理 |
|---|---|---|
| `tests/test_v2_product_fit_ap_discovery.py` | 产品发现、注册/冲突等 | 保留业务场景；改断言为独立 `fit_aps` 和拒绝普通设备写入 |
| `tests/test_v2_persistent_fit_ap_resources.py` | AP 资源查询/写入 | 保留；增加 entity domain、AC ownership、跨库 identity 校验 |
| `tests/test_v2_persistent_fit_ap_optical.py` | AP 光衰 scope/结果 | 保留；增加独立 AP ID 和 Raw receipt 绑定 |
| `tests/test_v2_fit_ap_cross_device_address_replay.py` | 同 IP/地址复用隔离 | 保留；把“不同 device_id”升级为“不同 fit_ap_id” |
| `tests/test_v2_fit_ap_assignment.py` | AP/AC assignment | 保留；增加 AC replacement 和不重叠 assignment |
| `tests/test_v2_fit_ap_controller_history.py` | 连接历史 | 保留；验证退役后可回放且不改当前归属 |
| `tests/test_v2_product_fit_ap_optical_*.py` | Product 生命周期/重启/drain | 保留；验证 AP target 不走普通设备 CRUD |
| `tests/test_v2d_fit_ap_history_recovered.py` | 恢复历史 | 保留；补充独立身份和 evidence chain |
| `apps/desktop_renderer/.../V2IntegerDeviceManagementView.test.ts` | 普通目录隐藏 AP | 不删除；增加后端拒绝和 AC wireless 正向入口测试 |
| `apps/desktop_renderer/.../DeviceManagementInventory.test.ts` | AP 列表/分页/批量操作 | 拆分普通设备与 AP 场景，确保批量退役只作用于普通设备 |

## 2. 必须新增的 Product 级断言

1. 普通 `POST /devices` 使用 `kind=fit_ap` 被拒绝且 Static 无写入。
2. 普通设备详情/replace/retire 指向 AP 被拒绝且 Current/History 不变。
3. AC wireless discover 创建 AP 只能写入 `fit_aps`，不能写入 `devices`。
4. 同一 AC 两个 AP 同 IP 仍有两个 `fit_ap_id`。
5. 同一 AP 改 IP 保持 `fit_ap_id`，只新增 observation/evidence。
6. 两个 AC 同 APID/MAC 冲突返回 `AMBIGUOUS`，不自动合并。
7. 重复 receipt/task/session/generation 幂等，不重复创建 AP/History。
8. AP 消失不自动删除/退役 Static 身份，恢复复用原 ID（身份可核验时）。
9. AP 交换机/普通设备批量退役不会改变 AP。
10. Raw 写入后 Facts 失败保留 Raw，Current 不被失败覆盖。

## 3. 分层执行顺序

### Repository/Schema smoke

验证独立表、FK、唯一约束、AC-only 外键、删除保护和 `quick_check`。这些测试不能替代 Product 测试。

### Product backend

使用正式 HTTP/IPC Product 入口，检查响应、写入四库和 Raw receipt。禁止直接调用 Repository 作为唯一证据。

### Renderer

验证普通设备页面没有 AP 写入口，AC wireless 页面可列出/进入 AP 详情，错误状态不伪装成功。

### Lifecycle

验证 duplicate start、stop、drain、recovery、stale generation 和资源释放；与 ROG 公共任务契约联调。

## 4. 不应保留的旧断言

- “`devices.kind='fit_ap'` 行存在即注册成功”。
- “AP ID 等于普通 `device_id` 即身份正确”。
- “Renderer 过滤了 AP 即边界正确”。
- “相同 IP/名称/APID 即一定同一设备”。
- “Repository 单测通过即 Product 已通过”。

## 5. 执行状态

- CODE：当前旧模型有实现；独立模型 `NOT IMPLEMENTED`。
- TEST：现有测试可复用，但尚未按独立模型执行，`NOT VERIFIED`。
- PRODUCT/WINDOWS/ELECTRON/GOLDEN/FIELD：`NOT VERIFIED`。
