# Phase D0.1.1｜29 Ping 指标语义

状态：`PASS`（注册表、合成 Adapter 和定向测试）；真实旧版只读接入：`NOT VERIFIED`

## 语义审计结论

普通 Ping 与 Heartbeat Ping 使用同一组 Fleet Ping 样本。旧版 `FleetPingSupervisor._record_sample()` 写入 `ts`、`rtt_ms`、`ok` 和目标/MR 关联，趋势摘要由 `ground_unattended_ping_summaries` 保留；Heartbeat 状态仍可依据持久化 `ok` 独立判断，但不能把 RTT 再注册成第二条数据源。

因此 V2 只保留规范指标 `ping_rtt`，并将以下名称作为兼容别名：

| 规范 metric_id | display_name | aliases | source_id | data_adapter |
| --- | --- | --- | --- | --- |
| `ping_rtt` | Ping RTT | `heartbeat_rtt`, `rtt_display_ms` | `ground.fleet_ping` | `fleet_ping_history` |
| `ping_loss` | Ping 丢包率 | `heartbeat_loss`, `loss_percent` | `ground.fleet_ping` | `fleet_ping_history` |

别名在查询规范化阶段映射到规范 ID，并通过 `Set` 去重；不会产生第二条 Track、第二次查询或重复统计。

## Quick Ping / kuaiping

旧版 Quick Ping 的证据链为：

1. Producer：`QuickPingService`，底层使用 fping v5 runner；
2. 查询：`QuickPingService.query_samples()`，有界读取 `quick_ping/*.ndjson`；
3. 原始记录：`quick_ping_run_id`、`site_id`、`target_ip`、MR 关联、`received_at` 和嵌套 `sample`；
4. 样本字段：`sample.ok`、`sample.rtt_ms`、序号和错误信息；
5. SQLite：`ground_unattended_quick_ping_runs`、`..._stats`、`..._events` 保存运行/统计/生命周期元数据，不复制样本正文；
6. 时间语义：查询按记录的 `received_at` 过滤；D0.1.1 以 `sample_time` 注册，真实历史接入时仍须按原字段和时区合同对账。

V2 只注册旧代码和 Fixture 已证明存在的两个 Quick Ping 时序指标：

| metric_id | display_name | source_id | authoritative_source |
| --- | --- | --- | --- |
| `quick_ping_rtt` | Quick Ping RTT | `ground.quick_ping` | `QuickPingService.query_samples -> sample.rtt_ms` |
| `quick_ping_loss` | Quick Ping 丢包率 | `ground.quick_ping` | `sample.ok -> point_values.loss_percent` |

Quick Ping 不归并到 `ping_rtt`，也不额外生成不存在的 jitter、吞吐或状态时序。Quick Ping 事件绑定 `ground.quick_ping`，与普通 Ping 事件分开关联。

## 注册表字段

`HistoryV2MetricDefinition` 现在包含：`metric_id`、`display_name`、`aliases`、`source_id`、`data_adapter`、`unit`、`metric_type`、`aggregation_type`、`authoritative_source` 和 `timestamp_semantics`，同时保留 D0.1 的 `key`、`label`、`kind` 兼容字段。

## 验证

- `heartbeat_rtt` 不出现在 Ground 注册表，只能解析为 `ping_rtt`；
- `heartbeat_rtt + ping_rtt` 只生成一个 `ping_rtt`；
- `kuaiping_rtt + quick_ping_rtt` 只生成一个 `quick_ping_rtt`；
- `ground.fleet_ping` 与 `ground.quick_ping` 在点和事件中保持不同 source；
- 测试：`historyV2.test.ts` 语义、别名、来源和空指标边界通过。

