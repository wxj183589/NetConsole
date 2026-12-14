# HZL10 Ground 数据结构与现有接入映射

## 1. 结论先行

审计初始基线中 V2 `apps/desktop_renderer/src/adapters/historyV2.ts` 的四个 adapter 全部调用合成生成器；本轮随后新增了独立的 `ARCHIVE / READ ONLY` Ground adapter 和只读归档服务，真实接入不复用正式 ApplicationService，也不改变默认合成模式。当前真实接入范围仅覆盖本备份确实存在的 Ping、MR 状态、MESH 事件/状态和 Ground 事件。

现有真实后端已经具备 Ground 历史、Raw、Heartbeat 和 Quick Ping 的业务接口，但默认连接的是当前业务数据根，不应把用户指定的备份目录直接当作正式 DataRoot。安全接入需要独立的 `ARCHIVE / READ ONLY` 数据源边界。

## 2. 规范映射

| 规范指标/数据 | 真实来源 | 真实字段 | 时间语义 | 当前审计结论 |
| --- | --- | --- | --- | --- |
| `ping_rtt`（普通 Ping/Heartbeat 唯一指标） | `heartbeat/fleet_ping/.../*.ndjson`；SQLite `ping_summaries` | `ts`、`ok`、`rtt_ms`；汇总为 `min_rtt_ms`/`avg_rtt_ms`/`max_rtt_ms` | `sample_time` | 可读；不能再拆成 Heartbeat RTT 与 Ping RTT 两条 |
| Ping 丢包率 | 同上 | `ok`、`loss_rate_percent` | `sample_time` | 可由 Raw 或按桶 summary 读取；缺失不填 0 |
| MR 在线/离线 | SQLite `ground_unattended_events`、AC snapshot | 事件 `ts`/`event_type`；AC `mr_online_status` | 事件为 `event_time`；AC 同时有 `received_at`/`device_time` | 可读；需保留状态切换而非连续线 |
| MESH 事件/状态 | SQLite `ground_unattended_wmesh_events`；Syslog Raw | `event_type`、`event_time`、`event_time_source`、`raw_file_id`、`raw_line_number` | `event_time`，来源显式保留 | 可读；事件与 Raw 证据可关联 |
| AC/MR/AP 位置 | `active/*/ac_snapshots/*.jsonl`，2026-11-21 归档 ZIP，SQLite `ac_snapshots` | `mr_id`、`train_id`、`peer_ap_name`、`peer_ap_mac`、`station`、`rssi`、`freshness_status` | `received_at` 与 `device_time` 均为无时区字符串 | 可读；必须显式声明站点时区策略，不能直接按 UTC 解释 |
| Syslog | `active/*/realtime/syslog/**/*.ndjson` | 普通行直接包含 `receive_time`；parser spool 使用 `envelope` 和 `record` 嵌套；`raw_text` 保留设备回显 | `receive_time`；设备时间只在 `raw_text` 中可见 | 可读；原始字段 `device_time/event_type/event_family` 大量为空 |
| Quick Ping/kuaiping | 期望 `quick_ping/*.ndjson` 与 Quick Ping 表 | 本备份中不存在 | 不适用 | **不可用；必须显示缺失，不能映射到普通 Ping** |

## 3. Heartbeat/Ping 结构

典型记录包含 `sample_id`、`ts`、`site_id`、`target_ip`、`train_id`、`mr_id`、`mr_role`、`ok`、`rtt_ms`、`seq`、`current_ap_name` 和 `rssi`。全量流式检查：11,279,774 条真实样本，JSON 格式错误 0，空行 0，`ts` 有效 11,279,774 条；`rtt_ms` 缺失 11,791 条，主要对应失败/丢包样本，不能转换成 RTT=0。文件内 `sample_id` 重复未发现。`layout.jsonl` 是元数据，不是样本。

`.ndjson` 与 `.ndjson.gz` 是同一批 Fleet Ping 的未压缩/压缩存储关系；读取器应以 Raw 注册表和 digest 为准，避免两份都计数。

## 4. Timeline 结构

Timeline 主要是 `record_type=correlation`，使用 `ts` 关联 Ping 样本；`record_type=correlation_update` 使用 `transition_at` 表达 AP 切换前后信息，不提供 `ts`。全量流式检查发现 11,485,833 条记录、JSON 错误 0；其中约 206,359 条 transition update 没有 `ts`。文件序列不是严格按同一字段单调排列，不能把文件行号当作事件时间排序依据。

## 5. Syslog 结构与时间语义

普通 Raw 行直接携带 `receive_time`、`global_receive_sequence`、`raw_text`、`device_uuid`、`train_id`、`mr_role` 等字段。parser spool 行使用 `envelope` 和 `record` 嵌套，并保留 `raw_file_id`、`raw_line_number` 和 `raw_persist_time`。原始流式扫描共 592,276 行、JSON 错误 0；`receive_time` 都可从直接字段或嵌套 envelope/record 获得，`device_time`、`event_type`、`event_family` 原始字段为空，设备时间只能从 `raw_text` 的厂商回显中另行解析。

`global_receive_sequence` 在跨文件范围并非唯一，原始证据引用必须使用 `raw_file_id + raw_line_number`，不能只使用 sequence。SQLite 已固化时间选择结果：`RECEIVE_TIME + CLOCK_OFFSET` 296,161 条、`RECEIVE_TIME + CLOCK_JUMP` 825 条、`DEVICE_TIME + COMPLETE` 392 条、`DEVICE_TIME + DUPLICATE` 19 条。接入层必须保留 `event_time_source`、`data_quality` 和 `clock_offset_ms`。

## 6. AC 快照结构

活动目录流式读取 282,361 条；2026-11-21 归档 ZIP 的 AC 成员补齐 SQLite 中该日 76,509 条，SQLite 六个运行日合计 358,870 条。字段稳定包含 `snapshot_id`、`run_id`、`ac_device_id`、`received_at`、`device_time`、`mr_id`、`mr_online_status`、`peer_ap_name`、`peer_ap_mac`、`station`、`rssi`、`freshness_status` 和 `raw_source_reference`。

活动目录中发现 137,629 条 `train_id` 为空，主要是非 MR 或无法建立列车关联的 AC/AP 记录；不能通过名称模糊补齐。`snapshot_id + mr_id` 重复未发现。`mr_online_status` 实际有 offline 183,537、online 86,198、stale 12,626；`freshness_status` 有 fresh 269,735、recent 12,438、stale 188。缺失关联应表现为数据质量/未关联状态。

## 7. Quick Ping 结论

目录搜索没有 `quick_ping` 路径；SQLite 中以下表均为 0 行：

```text
ground_unattended_quick_ping_runs=0
ground_unattended_quick_ping_stats=0
ground_unattended_quick_ping_events=0
ground_unattended_quick_ping_target_runtime=0
```

因此 `quick_ping_rtt` 与 `quick_ping_loss` 在 HZL10 本次备份必须返回“无真实数据/未覆盖”，不能复用 `ping_rtt`，不能由 Heartbeat 的 `rtt_ms` 改名生成。

## 8. 当前实现与剩余差距

1. 备份 SQLite 的只读查询不能让正式业务 ApplicationService 直接指向该路径；本轮通过 `NETCONSOLE_GROUND_ARCHIVE_ROOT`、immutable SQLite 和独立 endpoint 隔离。
2. 当前归档服务主要读取 SQLite summary/state/event 表；Ping 原始文件按 `raw_files` 及 summary 引用保留来源边界，尚未实现所有 Raw 文件的逐记录图表回读。
3. 归档服务返回有界点数和事件数，支持取消信号传递；Renderer/Backend 内存和磁盘读取量尚未完成实机基准。
4. Quick Ping 在本备份中缺失，不能接入；完整 30 天覆盖也不存在。回放时钟和 Electron 真实归档截图已通过，见 39–41 号报告。

## 安全证据

```text
SOURCE_MODIFIED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_WRITTEN=0
REAL_DEVICE_ACCESSED=false
```
