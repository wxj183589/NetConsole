# W329｜测试替换与补强矩阵

## 1. 当前测试基线

本轮没有修改或执行测试代码。当前环境 `pytest` 不在 PATH，`python` 导入 `pytest` 返回 `ModuleNotFoundError`；没有安装全局依赖、创建新 venv 或删除已有环境。因此下面的“已有测试”表示代码资产存在，不表示本轮 PASS。

## 2. 现有测试按迁移影响分类

| 测试文件 | 当前验证 | 分表后的处理 | 状态 |
| --- | --- | --- | --- |
| `tests/test_v2_persistent_fit_ap.py` | `register_device(kind='fit_ap')`、AP/AC target guard、optical Raw | fixture 改为 AP 专用 repository；增加普通设备写入口拒绝 | PARTIAL |
| `tests/test_v2_product_fit_ap_discovery.py` | AP discovery idempotency、DHCP publication、replacement、Raw publication | 保留业务场景；SQL 断言从 `devices`/`fit_ap_ac` 改为 `fit_ap_devices`/typed relation | PARTIAL |
| `tests/test_v2_persistent_fit_ap_resources.py` | resource current/history、Raw-first、AC reassignment、failure rollback | 增加每个 AP fact 的 `fit_ap_id`、AC executor、typed receipt 断言 | PARTIAL |
| `tests/test_v2_fit_ap_assignment.py` | AC replacement period、late publish、history bounds | 改 AP FK；增加旧 AC 晚到结果不能覆盖新 AP current | PARTIAL |
| `tests/test_v2_catalog_ac_fit_ap_parent_child_adapter.py` | operation/child kind、receipt/evidence、drain owner | 增加 `target_kind` 不能伪造，ordinary target 与 AP target 不可互换 | PARTIAL |
| `tests/test_fit_ap_identity_reconciliation.py` | 旧 `ap_uuid/ac_device_uuid` 的 serial/MAC reconciliation | 保留为兼容层测试；不能代表 fresh V2 AP 表 | VERIFIED（资产存在） |
| `tests/test_fit_ap_global_serial_unique.py` | 旧 UUID/AP entity serial uniqueness、旧 schema upgrade | 明确归档/兼容测试；新增 fresh V2 AP identity tests | PARTIAL |
| `tests/test_fit_ap_resource_export.py` | 旧 AC resource export | 保留直到旧 Product consumer 退出；新增 AP table export contract | PARTIAL |
| `tests/test_ac_management_web_api.py` | AC/AP web list/detail/history/read-only boundary | 保留 API 回归；增加 AP typed ID 与 fresh repository adapter | PARTIAL |
| `apps/desktop_renderer/src/stores/acManagement.test.ts` | Renderer AP refresh/delete/metadata actions | 保留；增加普通设备 store 不可调用 AP mutation | PARTIAL |
| `apps/desktop_renderer/src/composables/useDeviceConsoleTab.test.ts` | temporary FIT-AP console context | 增加 AC/AP scope assertion；拒绝 ordinary device context 伪装 AP | PARTIAL |
| `apps/desktop_renderer/src/task-center/taskDetailPresentation.test.ts` | FIT_AP task display | 增加 entity type + executor AC + target AP 的展示和 mismatch 状态 | PARTIAL |
| `apps/desktop_renderer/src/views/devices/V2IntegerDeviceManagementView.test.ts` | V2 device list behavior | 增加列表不含 AP、AP ID 不能进入普通 CRUD | NOT VERIFIED（本轮未执行） |

## 3. 必须新增的 Product 级测试

### 3.1 实体边界

| 场景 | Product 入口 | 预期 |
| --- | --- | --- |
| ordinary create `kind=fit_ap` | ordinary device API | 4xx typed boundary error；Static 不产生 AP row。 |
| ordinary batch import `kind=fit_ap` | `/v2/integer/catalog/device-batch-import` | schema/业务拒绝；AC wireless discovery 才能创建。 |
| ordinary update AP ID | ordinary device update | 4xx；既有 AP identity 不变。 |
| ordinary batch retire AP ID | ordinary batch-retire | 4xx；FIT-AP 不被退役。 |
| ordinary archive list/export | ordinary catalog/archive | 结果不含 FIT-AP。 |
| AC wireless discovery | `/api/ac-management/refresh/fit-ap` 或 canonical AP endpoint | 创建/更新 `fit_ap_devices`，与 AC 归属一致。 |

### 3.2 身份隔离

| 场景 | 断言 |
| --- | --- |
| `device_id=7`, `fit_ap_id=7` | 两种 typed target 不得互认。 |
| 两个 AP 使用同一 IP | 两个 `fit_ap_id` 保持独立，Current/History/Raw 不串。 |
| 同一 AP DHCP 改址 | `fit_ap_id` 不变，地址观测更新。 |
| AP 换机但同位置/同 IP | 新 `fit_ap_id`；位置 relation 可继承，历史不合并。 |
| AP MAC/serial 冲突 | 明确 AMBIGUOUS/拒绝合并，不猜测。 |
| AC 更换 | assignment period 增长；旧 AC 晚到结果不能发布 Current。 |

### 3.3 四库证据

| 场景 | 断言 |
| --- | --- |
| 正常 AC AP 盘点 | task/session/generation、AC executor、AP target、Raw receipt、Facts、Current、History 完整一致。 |
| Facts 解析失败 | Raw receipt 保留；Facts 标记失败；已有 Current 不被覆盖。 |
| Raw 写入失败 | Tasks 失败/不完整；Facts/Current 不伪造成功。 |
| AP offline | Current 状态可解释；历史事件可回放；Static identity 保留。 |
| AP retired | 新任务拒绝；旧 History/Raw 可读。 |

## 4. 旧测试不能直接作为新模型证明的原因

以下断言与用户目标冲突，迁移时必须改写而不是简单保留：

```python
site.register_device("AP", kind="fit_ap")
SELECT ... FROM devices WHERE kind='fit_ap'
SELECT ... FROM fit_ap_ac WHERE fit_ap_id=?
```

这些断言证明的是旧混合模型可用，不证明：

- 普通设备表拒绝 FIT-AP；
- AP 有独立主表；
- AP/普通设备 ID 不混淆；
- 普通 CRUD 与 AC wireless CRUD 已分离。

## 5. 旧/兼容测试处理

| 资产 | 处理 |
| --- | --- |
| `tests/test_fit_ap_identity_reconciliation.py` | 保留到兼容消费者确认迁出；标注 legacy/compat，不能作为 fresh V2 gate。 |
| `tests/test_fit_ap_global_serial_unique.py` | 保留协议/历史数据回归；增加独立 AP 表 fresh fixture。 |
| `tests/test_ac_management_web_api.py` | 如果旧 API 仍是 Product consumer，先迁移 repository；不得先删除。 |
| 旧 fixtures `ap_uuid/ac_device_uuid` | 只允许在隔离兼容测试中使用；新增 fresh V2 fixture 使用整数 AP ID。 |
| V2 `fit_ap_*` tests | 迁移 fixture 和 SQL 根；保留 Raw/history/assignment 业务断言。 |

## 6. 测试执行门禁

1. Linux 静态/单元测试不能替代 Windows/Electron Product 测试。
2. Test file 存在不能写成 PASS；本轮没有执行 pytest。
3. Product 测试必须从正式 API/Router 进入，不接受直接调用 Repository 作为唯一证据。
4. 至少一个测试验证四库引用和 Raw receipt，不得只断言 Current JSON。
5. 分表实施后必须执行 old schema absence test：`devices` 不允许 `kind='fit_ap'`。
6. 必须执行 ordinary API negative suite，防止 UI 隐藏但后端越界。
7. 必须执行 duplicate IP、identity collision、replacement、AC retirement 和 late result tests。

**测试迁移总体状态：BLOCKED（生产 Schema/API 尚未切换，当前测试不能证明目标分表已实现）。**

