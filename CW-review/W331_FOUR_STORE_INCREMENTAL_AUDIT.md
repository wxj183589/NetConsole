# W331｜四库增量审查

## 增量结论

当前远端 `nc-v2` 与 W330 基线一致，未产生新的四库生产提交。因此本报告不重复 W330 的全量调用链，只核对未集成 split 候选对四库的新增内容和剩余缺口。

状态：`PARTIAL / NOT VERIFIED`。

## 当前主线四库边界

| 库 | 当前证据 | FIT-AP 风险 |
| --- | --- | --- |
| Static | `devices`、`fit_ap_ac`，FIT-AP 仍是普通设备 kind | 实体所有权未分离 |
| Dynamic | `fit_ap_optical_current`、`fit_ap_resource_current` 使用 `fit_ap_id` 或 `ac_id`，但没有 Static split 外键 | 同数字/错类型引用风险 |
| Tasks | `collection_admissions` 等通用 `device_id` | AC 执行主体与 AP 观测对象需要显式 typed reference |
| History | `collection_history_index`、Facts/History 记录 Raw receipt，但 split 关系仍不完整 | 证据可有 receipt，但实体归属未由 split 模型闭合 |

关键源码：

- `src/netconsole/repositories/v2_integer_foundation.py:297-337,1139-1253,1375-1410`
- `src/netconsole/repositories/v2_persistent_collection_tasks.py:274-279`
- `src/netconsole/repositories/v2_persistent_fit_ap_resources.py:96-135`
- `src/netconsole/repositories/v2_persistent_fit_ap_optical.py:18-35`

## PR #163 的新增四库引用

`_create_fit_ap_subjects_schema()` 在 Tasks 和 History 侧创建 `collection_fit_ap_subjects`：

- `task_id/session_id` 绑定同库任务/会话。
- `entity_kind` 固定为 `FIT_AP`。
- 保存 `fit_ap_id`、`ac_id`。
- History 侧要求 `raw_receipt_sha256`。
- 任务侧通过 `(task_id, session_id)` 关联 Session。

测试 `tests/test_v2_fit_ap_static_split.py:149-215` 覆盖了 task/session 与 receipt 形状，并验证“读回不从当前 AC 归属推导原始 AC”。这证明了局部证据绑定，但不是四库闭环：测试没有同时打开 Static、Tasks、History，核对 `fit_ap_devices(fit_ap_id, ac_id)` 存在性、AC 归属和同一 generation。

## 未解决的四库问题

### P0：跨库类型引用没有写入门禁

跨 SQLite 不能使用数据库 FK；仅有 `entity_kind='FIT_AP'` 和正整数不足以拒绝“存在同号普通设备但不存在同号 FIT-AP”的引用。必须在 Product writer/readback 中执行：

```text
Static schema/site snapshot
  -> fit_ap_id exists and is active/retired as expected
  -> ac_id exists and is kind=ac
  -> AP belongs to that AC at the task generation
Tasks/History subject
  -> task/session/generation matches
  -> Raw receipt matches History terminal evidence
```

### P1：Current/Facts 仍主要以旧模型表达

`fit_ap_resource_current/facts` 主要以 `ac_id/address_id` 表示 AC 采集结果；`fit_ap_optical_current` 有 `fit_ap_id`，但没有 split Static 的类型核证。PR #163 没有把这些现有表整体替换为 `fit_ap_devices` 引用，也没有新增对应的 cross-store cold-read test。

### P1：退役与历史读取策略未闭合

PR split Static 触发器阻止直接删除 FIT-AP、阻止仍有 active AP 时直接退役 AC；但 Dynamic/Tasks/History 侧没有展示对 retired FIT-AP 的统一冷读策略。必须明确“退役后可回放历史、不可继续新采集”的应用级规则。

## 可执行的最小补强

1. 定义同一 `entity_kind + entity_id` 合同，不能让裸 `device_id` 在 split Product 中隐式承载 FIT-AP。
2. 在四库初始化/打开时做 schema/profile compatibility check，拒绝混合 v3/v4 stores。
3. 增加 Product 级同号不同类型、AP/AC 错绑、Raw receipt 错配、冷启动冷读测试。
4. 对失败/取消保留 Raw receipt；Current 只由核证成功事实更新。
5. 在 FIT-AP retired 后禁止新任务，但允许 History/Raw 读。

