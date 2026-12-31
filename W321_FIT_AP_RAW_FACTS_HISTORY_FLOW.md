# W321｜FIT-AP Raw/Facts/Current/History 流程

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

## 1. 正常流程

```text
AC Wireless Product入口
  -> Scheduler/Owner 接纳 AC wireless discovery
  -> Task + Session + Generation
  -> Collector 执行 dis wlan ap all
  -> Raw receipt（不可变、hash、source、received_at）
  -> Parser + FIT_AP Identity Resolver
  -> Facts（每条 AP 的解析状态/属性/证据）
  -> Current guard（只发布有效且新鲜结果）
  -> History append（事实、事件、状态、receipt 链接）
  -> Renderer 列表/详情/历史/Raw 回放
```

Raw receipt 必须先成功落盘；Facts、Current、History 可以重试，但不能伪造 Raw 已存在。

## 2. Facts 结果状态

| 状态 | 含义 | Current 行为 | History 行为 |
|---|---|---|---|
| `OBSERVED`/`PARSED` | 属性和身份已解析 | 可更新对应字段 | 追加事实并绑定 receipt |
| `UNCONFIRMED` | 有输出但身份不足 | 不创建/不改 confirmed identity | 追加未确认事实 |
| `AMBIGUOUS` | 候选冲突 | 不自动合并、不覆盖 Current | 追加冲突事件 |
| `RAW_ONLY` | Raw 完整但解析失败 | 保留旧有效 Current | 追加 Raw-only 事件 |
| `MISSING` | 本轮未发现或结果明确缺失 | 按策略标记，不删除身份 | 追加缺失事件 |
| `FAILED` | 任务/写入/解析失败 | 禁止覆盖有效 Current | 追加失败和错误证据 |
| `CANCELLED` | 用户/宿主取消 | 不当成功 | 追加取消事件和 partial receipt（如有） |

## 3. 身份解析规则

1. 先确认 `site_id`、`ac_id`、task/session/generation 和 Raw hash。
2. 用 AC 作用域的稳定 APID/核验属性查找候选。
3. 同名、同 IP、同 APID、同 MAC 但证据冲突时，返回 `AMBIGUOUS`。
4. 仅唯一核证通过后写入 `fit_aps`/assignment。
5. 地址改变只更新观测属性，不创建新身份。
6. 新硬件只有显式 replacement 证据才能继承位置，不继承旧 AP ID。

## 4. Current 发布保护

Current writer 必须拒绝：旧 generation、旧 launch、不同 site、不同 AP entity kind、缺 receipt、parse failure、身份冲突和未确认结果。失败任务可以更新失败状态或诊断记录，但不得把有效光衰/在线事实清空成“成功的空值”。

## 5. 回放要求

AP 详情需要能够从 `History -> receipt_id/evidence_sha256 -> Raw` 定位原文；历史查询不能只依赖当前 `fit_aps.ac_id`，因为 AP 可能已退役或更换 AC。跨页排序使用确定的 observed/received 时间和稳定 ID tie-break，避免重复/遗漏。
