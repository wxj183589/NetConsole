# W314｜FIT-AP 四库引用设计

## 1. 目标

本设计把 FIT-AP 独立身份传播到 Static、Dynamic、Tasks、History，并保留 `raw/` 证据目录。当前主线的四库启动和 Raw-first 机制作为基础复用；本文件不修改公共契约。

起始审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`；完成前远端回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。增量代码增强了部分 FIT-AP/Syslog 证据处理，但未改变四库 DDL。

## 2. 四库职责

| 存储 | FIT-AP 应保存 | 不应保存 |
|---|---|---|
| Static | `fit_ap_id`、`ac_id`、Radio/WLAN 定义、物理位置、退役标记、明确的关系/替换元数据 | 每次采集地址、临时在线状态、Raw正文 |
| Dynamic | 最新有效光衰、无线资源和地址观测；`source_id/generation_id/observed_at_ns/evidence` | 稳定身份的唯一事实、不可变历史 |
| Tasks | task/session/generation、父子任务、目标身份、停止/排空/恢复状态、Raw receipt 元数据 | 业务历史事实的权威副本 |
| History | 解析确认的历史事实、执行身份、Raw locator/evidence、时间字段和状态 | 当前可变状态、秘密凭据 |
| Raw | 原始 AC 回包、接收时间、校验值、来源、receipt | 被解析结果覆盖的“修正版原文” |

## 3. 推荐引用元组

所有 FIT-AP 相关 Facts/Current/History 记录至少保留：

```text
site_id
ac_id
fit_ap_id
task_id
session_id
generation_id
source_id
observed_at_ns
received_at_ns
raw_receipt_id / raw_locator
evidence_sha256
```

`observed_address` 作为观测字段随事实出现，不参与身份键。若产品需要按地址查询，查询必须先限定 `site_id` 和 `fit_ap_id/ac_id`，并注明这是地址观测筛选而不是身份解析。

## 4. 跨库一致性策略

SQLite 文件之间不能声明真正的跨文件 `FOREIGN KEY`。因此不能声称四库存在数据库级跨库 FK。建议采用以下边界：

1. **写入前校验**：Product writer 在 Static/Tasks 只读快照中校验 `site_id/ac_id/fit_ap_id` 的活动关系。
2. **同一 receipt**：先分配 Tasks identity/Raw receipt，再写 Facts/Current/History；缺 receipt 不得晋级。
3. **身份快照**：Raw receipt 中保存当时的整数身份和名称快照，名称变化不影响回放。
4. **发布顺序**：Raw close/verified → Facts → guarded Current / History；失败保留 Raw，不推进无证据 Current。
5. **回读校验**：查询端核对四库中的身份元组和 evidence hash，发现不一致返回 `UNKNOWN`/`CONFLICT`，不能猜测修复。
6. **删除策略**：Static 只软退役；History/Raw 不因 Static 退役而级联删除。
7. **修复策略**：跨库不一致生成诊断/repair task，不在页面请求中静默补写。

## 5. 生命周期

### 正常采集

```text
Tasks admit(target fit_ap_id)
  → Raw receipt reserved and written
  → Facts parse succeeds
  → Dynamic Current replaced only if generation/evidence is newer and valid
  → History immutable fact appended/indexed
```

### 解析失败

- Raw 保留且可下载。
- Tasks 标记 parse failure/partial。
- Current 保留上一条有效事实。
- History 可记录失败事件，但不能伪造成功事实。

### 停止/取消/排空未确认

- Tasks 记录 stop/drain state；`DRAIN_UNCONFIRMED` 不等于 `STOPPED`。
- 已关闭的 Raw receipt 仍可入 History；未关闭的证据不能发布完整 Facts。
- Current 不被失败/取消结果清空，除非业务契约明确把“已确认离线”作为新事实。

### 退役和换机

- 旧 AP Static 软退役；其 History/Raw 保留。
- 新 AP 获得新 ID，新的 Raw/Facts/Current 只能使用新 ID。
- 位置继承是显式关系/操作证据；不能依据 IP、名称或同一 AC 自动继承身份。

## 6. 当前主线映射

当前 `fit_ap_resource_facts` 以 `task_id/session_id/site_id/ac_id/address_id/source_id/generation_id/evidence/resources_json` 保存 AC 资源事实，`fit_ap_optical_current` 保存光衰 Current；这些是可复用的执行证据骨架。但资源 facts 仍以 AC/address + JSON 为主，Static AP 身份由 `devices`/`fit_ap_ac` 提供，和目标独立 `fit_aps` 表之间存在结构差异。

## 7. 必须阻止的查询/写入

- 普通设备批量退役直接接收 FIT-AP ID。
- `address_id` 或 `address` 单独定位 FIT-AP。
- AC 资源 JSON 中只保存 AP 名称而没有 `fit_ap_id`。
- Facts 成功但无 Raw receipt。
- 旧 generation 写入 Current。
- Static 物理位置删除触发 History/Raw cascade。

## 8. 设计决策状态

| 决策 | 状态 |
|---|---|
| 独立 `fit_aps` 实体 | 待 ROG/用户确认后落地 |
| IP 仅观测属性 | 用户已明确；当前代码契约需收口 |
| 跨库不用 FK、用边界校验 | 由 SQLite 文件边界决定，建议采用 |
| 历史 Raw 永不因退役删除 | 已与 V2 证据原则一致 |

