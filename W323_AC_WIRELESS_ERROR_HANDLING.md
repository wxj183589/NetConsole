# W323｜AC 无线管理错误处理

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。错误状态不得伪装成成功或离线。

| 场景 | 产品结果 | 数据行为 | 页面表现 |
|---|---|---|---|
| AP 身份冲突 | `409 AMBIGUOUS` | Raw/Facts 保留；不写 confirmed Static/Current | “有冲突”，提供证据入口 |
| 身份不足 | `422 UNCONFIRMED` | Raw 保留；不自动注册 AP | “未核证”，允许诊断/人工处理 |
| 完全相同重复盘点 | 幂等成功 | 不创建新 AP/History 重复项；更新 receipt 索引 | 显示已完成/已复用 |
| AP 一次未发现 | 完成或部分完成（按契约） | 不删除/退役 Static；Current 可标记 MISSING/UNKNOWN | 未知/未观测，不显示成功在线 |
| AP 改 IP | 成功 | 同 `fit_ap_id`，新 observation/evidence | 地址更新但身份不变 |
| 两 AP 同 IP | 仍可分别展示 | 两个 `fit_ap_id`，禁止合并 | 地址冲突/多资源提示 |
| AP 与 AC 归属不匹配 | `409` | 不写目标 Current/assignment | 归属冲突 |
| 普通设备 API 操作 AP | `403/409` | 无 Static/Current/History 写入 | 无权限/错误边界 |
| AC 有 AP 依赖时退役 | `409` | 不级联删除；要求显式处置 | 显示依赖列表 |
| Raw 写入失败 | `503 FAILED` | 不产生可成功解释的 Facts/Current | 采集失败并可重试 |
| Raw 完整但解析失败 | `RAW_ONLY` | 保留 Raw；Current 不被失败覆盖 | 仅原始数据 |
| stale generation/launch | `409` | 拒绝 Current/History 误写 | 结果过期 |
| writer/host 异常退出 | recovery pending | 已写 Raw 保留，任务非成功 | 恢复中/未确认 |

所有错误应尽量包含 `site_id/ac_id/fit_ap_id/task_id/session_id/generation_id`、错误码和 receipt/evidence 引用。没有 ID 时不得用名称/IP猜测并返回另一个 AP。

## 失败恢复原则

1. 先保留证据，再报告错误。
2. 失败不覆盖有效 Current。
3. 取消/排空未确认不显示 STOPPED 成功。
4. 恢复只能 claim 同一合法 generation 或显式新 generation；不重复派发旧任务。
5. UI 必须区分 UNKNOWN、FAILED、RAW_ONLY、UNCONFIRMED、PARTIAL。
