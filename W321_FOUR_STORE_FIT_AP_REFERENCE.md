# W321｜四库 FIT-AP 身份关联设计

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。目标模型承接 W319，当前代码仍是 `devices.kind='fit_ap'`，所以本文件是目标设计，不是已实现状态。

## 1. 四库职责

| 存储 | FIT-AP 内容 | 允许写入 | 不应承担 |
|---|---|---|---|
| Static | `ac_devices`、`fit_aps`、AC 归属、Radio/WLAN 静态资源、位置/退役标记 | 经过身份核验的 AC wireless writer | 最新状态、任务执行结果、可变 IP 身份 |
| Dynamic | 最新有效在线、光衰、Radio/WLAN 状态、最近观测 | 绑定 task/session/generation/evidence 的 current writer | 稳定身份、未经证据的换机判断 |
| Tasks | AC 无线盘点、光衰和资源任务的 task/session/generation、目标域、生命周期 | Scheduler/Owner/Task writer | 解析事实、稳定 AP 主数据 |
| History | 不可变事实、事件、历史状态、receipt/raw 定位、归属时间线 | history writer/recovery writer | 覆盖式 current、普通设备 CRUD |
| Raw（证据目录） | AC `dis wlan ap all` 原文、光衰和资源原始响应、hash/长度/来源 | receipt writer，一次写入 | 设备身份主数据或可变 UI 缓存 |

## 2. 身份字段约定

每个 AP 相关跨库记录至少包含：

```text
site_id
entity_kind = fit_ap
fit_ap_id
ac_id
task_id / session_id / generation_id (如由任务产生)
receipt_id 或 evidence_sha256
observed_at_ns / received_at_ns (如有)
```

`device_id` 只表示普通设备/AC 实体；`fit_ap_id` 只表示 AP 实体。跨 SQLite 文件没有数据库级外键时，应用层必须在写入前后验证这两个 ID 域不混用。

## 3. 生命周期写入顺序

1. Product 只提交 AC wireless 目标和站点范围。
2. Scheduler/Owner 产生任务、session、generation。
3. Collector 获得 AC 原始输出并先写不可变 Raw receipt。
4. Parser/identity resolver 以 Raw 证据解析 AP；确认后才允许 Static `fit_aps` 写入或更新归属。
5. Facts 写入解析结果，保留 `UNCONFIRMED`/`AMBIGUOUS`/`RAW_ONLY` 状态。
6. Dynamic 仅在 generation 新鲜、证据完整且结果可发布时更新 Current。
7. History 记录不可变事实、状态转移、归属/替换和 receipt 定位。

任何一步失败，都不能把失败当作成功并覆盖旧有效 Current。

## 4. 失败与退役

- AP 盘点缺失：保留 Static 身份；Dynamic 标记 `MISSING`/`UNKNOWN`（策略需 ROG 确认），不自动删除。
- AP 恢复：核验成功后复用原 `fit_ap_id`。
- AP 换机：新硬件新建 `fit_ap_id`，物理位置继承必须有独立证据和 replacement 记录。
- AC 退役：有在役 AP 时拒绝直接级联删除；先执行显式归属处置，历史仍可回放。
- AP 退役：只改变 Static retired/assignment 状态，不删除 Raw/History。

## 5. 当前实现差异

当前 `v2_integer_foundation.py` 的 `fit_ap_optical_current`、`fit_ap_resource_current`、`fit_ap_resource_facts` 已有 AP 专用数据列，但 Static FK 仍回到 `devices`；这是一种“专用业务表 + 混合实体主表”，尚未满足独立实体要求。
