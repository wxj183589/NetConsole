# W321｜四库跨存储完整性规则

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

SQLite 文件之间没有数据库级外键时，以下规则必须由 Product service/repository、初始化检查和恢复流程共同执行。

## 1. 必须执行的规则

| 编号 | 规则 | 违规结果 |
|---|---|---|
| R1 | 所有记录先校验 `site_id` | 拒绝写入 |
| R2 | `device_id` 与 `fit_ap_id` 是不同实体域，记录必须有 `entity_kind` | 拒绝混用 |
| R3 | AP `fit_ap_id` 必须存在于 Static 且归属于请求 `ac_id` | 409/UNCONFIRMED |
| R4 | Task/Session/Generation 必须存在且同站点、同目标域 | 拒绝发布 |
| R5 | Raw receipt 先于 Facts/Current/History | facts 可重试，不能伪造 receipt |
| R6 | Facts、Current、History 保存 receipt/evidence 引用 | 不能产生不可追溯记录 |
| R7 | 旧 generation、失败、冲突、未确认不能覆盖有效 Current | 保留旧 Current，记录诊断 |
| R8 | 退役/删除不级联删除 Raw/History | 拒绝 destructive cascade |
| R9 | 重复 receipt/task/generation 幂等 | 不重复创建身份/事实 |
| R10 | recovery claim 与原 launch/session/generation 一致 | stale claim 拒绝 |
| R11 | AP 归属 assignment 不重叠 | Static write 失败 |
| R12 | 同一 AC 下稳定 AP 属性唯一；冲突不自动合并 | `AMBIGUOUS` |

## 2. 初始化与运行时校验

初始化后至少检查：

- Static `ac_devices` 的每个 `ac_id` 在 `devices` 中为 `kind='ac'`；
- 每个 `fit_aps.ac_id` 指向有效 AC；
- Radio/WLAN 不指向其他 AP；
- Dynamic/Facts/History 的每个 AP 引用能回查 Static；
- 每个 receipt 的 site/source/generation 与任务一致；
- `PRAGMA quick_check`、`foreign_key_check` 通过；
- 未确认/冲突事实没有产生 confirmed Current；
- 退役 AP 的历史仍可读取。

## 3. 修复策略

发现孤儿记录时不得自动猜测身份。应冻结受影响的 Current 发布，生成诊断记录，保留 Raw/History，要求人工/产品规则确认后再修复 Static 或重放。修复必须是可重复、可审计、可回滚的批次，不能直接删除证据。

## 4. 验收查询类别

1. **身份隔离**：随机抽取普通设备和 AP，确认 ID 不交叉。
2. **归属隔离**：换 AC/退役后历史查询仍指向原证据，不把当前归属倒写进历史。
3. **证据链**：History → receipt → Raw 可定位且 hash 一致。
4. **失败保护**：注入 parser/current writer 失败，验证旧 Current 仍在。
5. **幂等**：相同 receipt 重放，计数和身份不增加。
6. **冷启动**：关闭/恢复后 task generation 和 AP history 不重复发布。

## 5. 当前状态

当前专用 AP current/facts 表和历史消费者提供了可复用基础；独立 `fit_aps` 主表、跨库 `entity_kind` 校验和上述完整性绿门尚未在当前主线形成，状态 `NOT IMPLEMENTED / NOT VERIFIED`。
