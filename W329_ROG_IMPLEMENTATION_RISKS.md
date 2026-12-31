# W329｜ROG 实施风险与最小修复边界

## 1. 风险登记

| ID | 等级 | 风险 | 代码证据 | 影响 |
| --- | --- | --- | --- | --- |
| R-01 | P0 | 普通设备模型仍可创建/保存 FIT-AP | `v2_integer_foundation.py:2527-2573` | 普通设备与 AC wireless 的产品边界可被内部 API 绕过。 |
| R-02 | P0 | `fit_ap_id` 仍是 `devices.device_id` | `v2_integer_foundation.py:1375-1410` | 分表后若部分迁移，任务、历史、光衰和替换记录会发生身份错绑。 |
| R-03 | P0 | 普通批量导入/归档/批处理接受 AP kind | `device_batch_import_export_router.py:15-20`、`v2_persistent_catalog.py:213-350`、`v2_persistent_device_batch.py:27-159` | AP 可从普通设备入口进入或被批量退役。 |
| R-04 | P1 | Dynamic optical 没有 AP 主表 FK | `v2_integer_foundation.py:1139-1166` | Current 可保留不存在的 AP ID。 |
| R-05 | P1 | AC resource facts 以 AC 级 JSON 为主 | `v2_integer_foundation.py:1228-1253` | 子 AP 事实不具备强类型逐行一致性。 |
| R-06 | P1 | Tasks/History 公共 `device_id` 无实体类型 | `v2_integer_foundation.py:297-339` | 同数值 device/AP ID 可能混淆。 |
| R-07 | P1 | 旧 UUID/AP entity 层与 V2 integer 层并存 | `core/database.py:1378-2247` | 两套 canonical identity 可能导致页面/历史读到不同 AP。 |
| R-08 | P1 | AP 终端通过普通 console 临时桥接 | `apps/desktop_renderer/src/composables/useDeviceConsoleTab.ts:49-52` | 需要显式授权/typed context，避免普通设备入口绕过。 |
| R-09 | P2 | Radio/WLAN 独立持久化主表缺失 | 当前扫描未找到 `fit_ap_radios`/`fit_ap_wlans` 生产 DDL | 子资源可能继续塞入 JSON/旧表，分表后难以约束。 |
| R-10 | P1 | 删除/退役策略分散 | `v2_persistent_device_batch.py:142-159`、`ac_management_router.py:511-529` | AC、AP、普通批量操作可能产生孤儿或破坏历史。 |

## 2. 最小实施方案（唯一推荐）

### 2.1 Schema

```text
devices
  device_id INTEGER PRIMARY KEY
  kind CHECK(kind IN ('switch','ac','mr','other'))

fit_ap_devices
  fit_ap_id INTEGER PRIMARY KEY
  ac_id INTEGER NOT NULL REFERENCES devices(device_id)
  ... AP identity and placement fields ...

fit_ap_radios
  fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id)
  radio_key TEXT NOT NULL

fit_ap_wlans
  fit_ap_id INTEGER NOT NULL REFERENCES fit_ap_devices(fit_ap_id)
  wlan_key TEXT NOT NULL
```

由于本产品采用 fresh V2 database，不需要把 V1 database 迁移成上述结构。正式实施仍需提供 schema version、fresh initialization、integrity check 和 rollback 方案。

### 2.2 API

- ordinary device CRUD/import/batch/archive：只处理 `devices`，永不接受/返回 FIT-AP；
- AC wireless API：只处理 `fit_ap_devices`，以 `ac_id + fit_ap_id` 显式 scope；
- AP detail/optical/radio/WLAN/history：使用 AP typed ID；
- AC discovery：执行主体是 AC，观测对象是 AP，二者都必须写入 task/evidence。

### 2.3 Four-store reference

不引入第三身份主表；使用明确列/类型：

```text
target_kind='device', target_device_id=N
target_kind='fit_ap', target_fit_ap_id=M
executor_device_id=AC_ID
```

Raw receipt、Facts、Current、History 都必须保留 `target_kind`/typed ID 和 `executor_device_id`。

## 3. 迁移顺序与停止条件

| 阶段 | 交付 | 停止条件 |
| --- | --- | --- |
| S1 | fresh DDL + schema tests | `devices` 仍允许 `fit_ap`，不得进入下一阶段。 |
| S2 | AP/AC repositories + discovery | AP 仍由 ordinary repository 创建，停止。 |
| S3 | Product API boundary | ordinary negative tests 未通过，停止。 |
| S4 | Dynamic/Tasks/History typed reference | 任一 Raw/Facts/Current/History 链断，停止。 |
| S5 | Renderer and Task Center | 页面仍通过普通入口操作 AP，停止。 |
| S6 | Product/Electron/Windows | 仅 Linux/Repository 测试通过，不得标记完成。 |

## 4. 不应引入的复杂度

本轮没有代码证据表明分表必须新增：

- 独立 CONTROL 签发服务；
- 高水位预留/烧号；
- Anchor 体系；
- 第二身份登记表；
- 额外 Writer Fencing。

现有 `Catalog` 的文件身份、publication、receipt、task/session/generation 保护可以继续复用，但不能被包装成“全局 AP 身份权威”。

只有当 ROG 另有明确产品需求要求跨根恢复/多写者身份签发时，才另行评估这些机制；它们不应作为本次 FIT-AP 分表的前置条件。

## 5. 未决决策（需 ROG 明确）

1. 新 AP 主键是否与普通设备使用同一全局整数空间，还是各表独立序列。用户本轮已要求“分别使用自己的整数主键”，因此默认采用各表独立序列；跨表必须 typed。
2. AC wireless canonical Product API 选择：现有 `/api/ac-management/*` 还是 `/api/v2/integer/catalog/*` 的 AP 专用子路由。两者不能继续各自写一套身份。
3. `core/database.py` UUID/AP entity 体系是运行时兼容消费者、只读历史工具，还是已无正式消费者。当前源码能证明它存在，不能证明可删除。
4. Radio/WLAN 是否首轮就建立独立表；用户要求清晰从属关系，建议首轮建立表或至少建立 typed child contract，不继续把它们仅放进任意 JSON。

## 6. 本轮结论

- **FIT-AP 分表：FAIL（当前未实现）**；
- **产品 API 边界：PARTIAL**；
- **四库 typed reference：PARTIAL**；
- **复杂身份基础设施必要性：PASS（未发现本任务的硬性必要性）**；
- **进入生产 Schema 实施：BLOCKED，直至 S1–S4 门禁明确并由 ROG 实施。**

