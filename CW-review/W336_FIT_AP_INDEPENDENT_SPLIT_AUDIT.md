# W336｜FIT-AP 独立分表增量审计

## 结论

**FAIL：不能进入 `nc-v2` 集成。**

A193/A194（PR #163）已经证明了独立 Static 基础表的部分约束，但没有形成可运行的 FIT-AP Product 业务闭环。当前远端 `nc-v2` 仍没有 `fit_ap_devices`、`fit_ap_radios`、`fit_ap_wlans`；候选分支与主线之间存在大量后续提交，不能直接合并或把候选测试结果当作当前主线证据。

## 审计基线与候选

- 仓库：`wxj183589/NetConsole`
- 本轮重新读取的 GitHub `nc-v2` HEAD：`d6042340c5e1164765ee2ff3b2db423ce50831e4`
- PR #163 / A194：`a9014cdfd341962e5c75638e6e6d6d9553a14248`
- A194 merge-base：`09ed2b29bce626da5a249059bfe5f73dd9ff9c53`
- PR 状态：OPEN、DRAFT、base=`nc-v2`，9 commits、9 files；不是集成证据。

候选相对当前主线的文件清单：

```text
src/netconsole/application/rail_transit/v2_integer_persistent_bootstrap.py
src/netconsole/backend/v2_persistent_catalog_child.py
src/netconsole/backend/v2_product_first_run.py
src/netconsole/repositories/v2_fit_ap_static_schema.py
src/netconsole/repositories/v2_integer_foundation.py
src/netconsole/repositories/v2_persistent_catalog.py
tests/test_v2_fit_ap_split_product_start.py
tests/test_v2_fit_ap_static_split.py
tests/test_v2_split_ordinary_device_boundary.py
```

## 已确认的正向证据

候选 `src/netconsole/repositories/v2_fit_ap_static_schema.py:10-59` 创建了 `fit_ap_devices`、`fit_ap_radios`、`fit_ap_wlans`，并为 FIT-AP ID、AC 类型、活动 AC 归属、不可删除/不可改 ID、Radio/WLAN 外键增加了 SQLite 约束。候选内存 SQLite 自检确认：

- AC 与 FIT-AP 可以使用同一个数字 ID，`read_fit_ap_static_assignment()` 返回精确的 `(fit_ap_id, ac_id)`。
- `devices` 的普通查询不会返回独立 `fit_ap_devices` 行。
- Radio/WLAN 行可以通过 `fit_ap_id` 外键写入。
- 候选 `git diff --check github/nc-v2...github/codex-A/A194-fit-ap-device-boundary`：PASS。

这些证据只证明候选 DDL/静态约束，不证明 Product 业务接管。

## Findings

### P0 W336-001｜现有 FIT-AP 消费者仍绑定旧 mixed identity，split site 无法运行

当前主线基础 DDL 仍在 `src/netconsole/repositories/v2_integer_foundation.py:1375-1398` 将 `fit_ap` 纳入 `devices.kind`，并创建 `fit_ap_ac(fit_ap_id -> devices.device_id)`。候选只在 fresh split Static 中替换这段结构，没有迁移现有消费者。

候选源码中仍可见旧路径：

- `src/netconsole/repositories/v2_integer_catalog.py:293,500,546,576` 查询 `devices.kind='fit_ap'` 或 `fit_ap_ac`。
- `src/netconsole/backend/v2_persistent_fit_ap_resources.py:180-217` 继续通过 `fit_ap_ac` 和 `devices.kind='fit_ap'` 解析归属。
- `src/netconsole/repositories/v2_persistent_fit_ap_resources.py:414` 继续把 FIT-AP 当作 `devices` 行。

在候选 split DDL 的 `:memory:` 自检中，已复现：

```text
ordinary_fit_ap_rows=[]
legacy_fit_ap_ac_consumer=OperationalError no such table: fit_ap_ac
```

因此候选一旦进入真实 Product 读路径，旧 Repository/采集/轨旁投影会返回空结果或直接失败。建议先建立按 `site_schema` 选择的 typed Repository/consumer 入口，并逐一迁移写入、读取、光衰、LLDP、轨旁投影、历史和导出消费者；不得仅以 DDL 替换宣布完成。

### P0 W336-002｜Product API/Renderer 没有形成可用的真实入口

A194 的 `src/netconsole/backend/v2_persistent_catalog_child.py:2404-2435` 只尝试导入 `netconsole.backend.v2_persistent_fit_ap_catalog`；模块不存在时按“standalone startup candidate”吞掉缺失并只暴露 `/api/v2/integer/ready`。因此 A194 本身的 split Product 只读服务没有 FIT-AP API。

A202 后续分支才新增 `v2_persistent_fit_ap_catalog.py` 和对应 Repository/API 测试；D198 又新增 `apps/desktop_renderer/src/api/v2FitApCatalog.ts` 和 `AcFitApCatalog.vue`。但 D198 的组件在该分支内只有自身测试引用，没有接入实际 AC 管理页面/导航；A202、A203、D198 也均未进入当前 `nc-v2`。当前结论只能是“候选代码存在”，不能是“API/Renderer 已接入”。

### P1 W336-003｜Radio/WLAN 只有关系骨架，没有子资源业务链

`fit_ap_radios` 与 `fit_ap_wlans` 当前只有 `(fit_ap_id, radio_id/wlan_id)` 主键和 FIT-AP 外键（`v2_fit_ap_static_schema.py:49-59`）。候选没有 Radio/WLAN 的名称/类型/配置字段、Repository、API、Renderer、Dynamic Current、History/Raw/Facts 读写或导出消费者。候选测试只验证能插入两个整数关系，不能证明 Radio/WLAN 子资源已经独立持久化或可用。

### P1 W336-004｜Tasks/History 绑定表没有生产写入/读取者，四库接线仍缺失

候选在 `src/netconsole/repositories/v2_integer_foundation.py:3044-3077` 创建 `collection_fit_ap_subjects`，但本轮源码检索只找到该表的建表代码和 `tests/test_v2_fit_ap_static_split.py:157-214` 测试操作，没有 Product Owner、采集任务、Dynamic Current、History Facts、Raw receipt 或回放消费者写入/读取它。Dynamic 也没有同候选配套的 FIT-AP 独立实体接线。

这属于 W337 的四库接管缺口，不能由 W336 的 Static DDL 代替。

### P1 W336-005｜创建/修改/退役 API 未完成迁移

候选 DDL 对删除和 AC 退役提供了触发器，但没有对应的独立 FIT-AP CRUD/退役 Repository 和 Product API。现有普通设备注册、修改、批量导入及轨旁/AC 业务入口仍按 `devices.kind='fit_ap'` 或 `fit_ap_ac` 编写。需要补充：

- 普通设备列表、创建、修改、批量导入和退役对 FIT-AP 的明确拒绝或排除；
- AC 作用域内 FIT-AP 的独立创建/修改/退役入口；
- AC 不存在、AC 类型错误、同号跨类型、错误 AC 归属、重复 Radio/WLAN 和已退役恢复的 API/Repository 负向测试；
- 事务提交后关闭数据库的冷读验证。

## 回归矩阵

| 检查 | 状态 | 证据/缺口 |
|---|---|---|
| GitHub 最新 `nc-v2` HEAD | PASS | `d6042340c5e1164765ee2ff3b2db423ce50831e4` |
| 当前主线已有独立 FIT-AP 三表 | FAIL | `git grep` 无 `fit_ap_devices/radios/wlans` |
| 候选静态 DDL 与同号隔离 | PASS（候选局部） | `:memory:` SQLite 自检；非 Product 验收 |
| 候选 `git diff --check` | PASS | A194 相对当前主线 |
| 候选定向 pytest | NOT RUN / BLOCKED | Python 进程无法在审计工作树创建 tempfile；未取得独立测试计数 |
| A202 Backend API | NOT VERIFIED | 远端分支存在，未进入当前主线；候选自身不含该模块 |
| D198 Renderer 页面接入 | NOT VERIFIED | 组件/测试存在，未发现实际 AC 页面消费者 |
| Dynamic Current | NOT VERIFIED | 候选未改独立 Dynamic 身份链 |
| Tasks/History/Raw/Facts | NOT VERIFIED | 只有绑定表骨架和测试，没有生产消费者 |
| Product/Electron/Windows | NOT RUN | 无最终主线候选、无实机证据 |
| 真实 AC/FIT-AP/现场/长稳 | NOT VERIFIED | 未连接真实设备 |

## 最小整改建议

1. 以 GitHub 最新 `d6042340c` 为基础选择性重放当前候选栈；A202 的 `a0949c9d` 已声明为 A194 的当前主线移植，不要同时重复合入旧 A193/A194 原始提交。
2. 先闭合 Static typed Repository、普通设备负向边界、AC/FIT-AP CRUD/退役和正式 Product API；不要先接入孤立 Renderer。
3. 把 A202/A203/D198 作为一个受控的 AC 目录 vertical slice 验证：真实 child route、Renderer 实际挂载、同号普通设备隔离和错误归属均需在最终集成 SHA 回归。
4. 明确定义 Radio/WLAN 子资源字段与四库生命周期；若本轮不实现，报告中必须保持 NOT VERIFIED，不得以空关系表宣称完成。
5. 补齐 Dynamic、Tasks、History、Raw/Facts 的精确 `(entity_kind, fit_ap_id, ac_id, generation/session/receipt)` 约束和关闭后冷读；随后再审计 W337。

## 集成判定

**NO-GO。** 当前只能接受为独立候选审查材料；不能合入 `nc-v2`，不能标记 FIT-AP 独立分表完成，也不能标记 Product/API/Renderer/四库/Windows 验证通过。

本报告未修改任何正式生产代码、数据库、真实数据或其他 A–G 工作树。
