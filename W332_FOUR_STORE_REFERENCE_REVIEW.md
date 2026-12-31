# W332｜四库引用实施审查

## 当前状态

**WAIT_ROG_IMPLEMENTATION**

基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`。相对 W330 无新增主线生产提交，本轮不重复四库架构盘点。

## 待审查增量清单

| Store | 实施后必须核实 |
| --- | --- |
| Static | `devices`、`fit_ap_devices`、AC/AP 归属、Radio/WLAN 关系和 FK/唯一约束。 |
| Dynamic | FIT-AP 在线、光衰、Radio/WLAN Current 的实体类型和 AP 级隔离。 |
| Tasks | AC 是执行主体，FIT-AP 是观测对象；task/session/generation 使用明确 typed reference。 |
| History | FIT-AP 历史、Facts、Raw receipt、回放查询不依赖裸整数猜测。 |

## 必须提供的代码证据

1. 跨 SQLite 读写位置和应用级完整性校验。
2. 同数字不同实体的拒绝测试。
3. 删除/退役后历史引用仍可读，且不覆盖已有 Current/History。
4. 新进程冷读时 Static/Dynamic/Tasks/History 身份一致。
5. 非法 `entity_type`/ID 组合在 Repository/API 层被拒绝。

## 当前结论

由于主线没有实施提交，四库引用审查状态为 `WAIT_ROG_IMPLEMENTATION`，不是 PASS、FAIL 或 VERIFIED。收到提交后按增量 diff 审查，不重新设计四库契约。
