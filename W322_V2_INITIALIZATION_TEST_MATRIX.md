# W322｜V2 初始化测试矩阵

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。测试状态是验收计划，不是已执行结果。

| 场景 | 预期 | CODE | TEST | PRODUCT | WINDOWS/ELECTRON | 当前状态 |
|---|---|---|---|---|---|---|
| 空目标目录 | 四库、Raw、manifest 原子创建 | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | BLOCKED：初始化入口未确认 |
| 目标目录非空 | 拒绝覆盖并要求确认 | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| SQLite < 3.37 | 预检失败，不建库 | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Static 创建失败 | 无健康 manifest，安全回滚 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Dynamic/Tasks/History 创建失败 | 前序库不被误认为完成 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Raw 目录不可写 | 初始化失败并诊断 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 并发双初始化 | 一个成功，另一个安全拒绝 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 纯 AC、无 AP | AC 可用，AP 集合为空 | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 一个 AC、多 AP | AP 独立 ID、归属正确 | NOT IMPLEMENTED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | BLOCKED：独立表未实现 |
| 普通设备尝试创建 AP | API/写入口拒绝 | NOT IMPLEMENTED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | BLOCKED |
| 重启后读取 manifest | 版本/根路径一致，不重复初始化 | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| quick_check/FK check | 四库完整性通过 | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 备份恢复 | 四库、Raw、身份和 manifest 一致 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |

## 判定规则

CODE 只表示源码可定位；TEST 需要实际执行；PRODUCT 需要正式入口；WINDOWS/ELECTRON 需要对应环境证据。任何一列没有证据都不能向右推导为 PASS。
