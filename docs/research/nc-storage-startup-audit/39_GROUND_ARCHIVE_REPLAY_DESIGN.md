# HZL10 Ground ARCHIVE / READ ONLY 回放设计

## 设计边界

- 目标站点：`hzl10`。
- 备份根通过 `NETCONSOLE_GROUND_ARCHIVE_ROOT` 显式配置；未配置时归档模式保持关闭。
- 归档服务不使用当前业务 DataRoot，不调用会触发采集、迁移或写入的正式 ApplicationService。
- SQLite 使用 `mode=ro&immutable=1`，连接后设置 `PRAGMA query_only=ON`；备份目录不生成索引、缓存或临时文件。
- Renderer 通过 `/api/rail-transit/ground-unattended/history-v2/archive` 访问归档；默认合成模式和旧版业务页面不变。

## 指标和时间语义

| Metric | 真实来源 | 回放语义 | 当前状态 |
| --- | --- | --- | --- |
| `ping_rtt` | `ground_unattended_ping_summaries`，与 Fleet Ping Raw 注册表对应 | `sample_time`；普通 Ping/Heartbeat 统一指标 | 已接入 |
| `ping_loss` | Ping summary 的 `loss_rate_percent` | `sample_time`；缺失值不转成 0 | 已接入 |
| `mr_online` | `ground_unattended_ac_snapshots.mr_online_status` | `received_at`；数据库无时区字段按 HZL10 +08:00 解释 | 已接入 |
| `mesh_state` | `ground_unattended_wmesh_events` | `event_time`，MESH_LINKUP/切换为在线状态 | 已接入 |
| Ground events | `ground_unattended_events` | `event_time`，单独事件轨道 | 已接入 |
| `quick_ping_*` | 预期 Quick Ping 表/目录 | 不适用 | 本备份缺失，明确不可用 |

Metric alias 只在边界归一：`heartbeat_rtt`/`rtt_display_ms` → `ping_rtt`，不会创建第二条 Track；Quick Ping 保留独立 Source ID，即使本次数据为空也不并入普通 Ping。

## 查询契约

- 支持 `raw`、`1m`、`5m`、`1h`；服务限制返回量为 100–10,000 点，按指标预算分配。
- 超出归档覆盖范围的时间窗口会被限制到可用范围，并在返回的 `query`、`full_start_time`、`full_end_time` 中保留实际边界。
- `raw` Ping 使用 `ap_segment` summary；长范围使用 `1m`/`5m` summary，并保留 min/avg/max 时间顺序点。状态和事件按各自事实表读取。
- 所有点保留 `source_id`、`data_quality`、`aggregation_type`、`raw_ref`；异常或无值不填充为 0。
- 事件点击由共享时间光标定位，事件详情包含 `event_time` 和 SQLite/Raw 引用。MESH 事件引用 `raw_file_id + raw_line_number`，避免使用跨文件不唯一的 sequence。

## Replay Clock

归档模式只显示历史回放控件，不把备份伪装成 Live：

- 播放/暂停、回到起点、0.5x/1x/2x/5x；所有 Track 共用 selected time 和 viewport。
- 实现基准为每 250ms 推进 15 秒历史时间，1x 等于 60 秒历史时间/现实秒；到当前可视窗口末端自动暂停。
- 点击事件会更新共享时间光标；拖动 Overview Navigator 仍由原有 viewport 联动处理。
- 查询取消仍沿用 `AbortController`；切换模块、数据源或组件卸载会停止回放 timer。

## 已知限制

1. 本备份没有 Quick Ping，相关轨道不能声称真实验证通过。
2. 当前归档读取器以 SQLite summary/state/event 为主，尚未把所有 11.2M Fleet Ping 原始记录逐条加载到图表。
3. 缺失 summary 点可以呈现为 gap，但连续空桶区间尚未生成独立 gap interval；不能据此宣称完整缺口可视化已完成。
4. 备份只覆盖约 8 天，30 天只能显示超出范围的实际边界，不能伪造 30 天数据。

## 安全证据

```text
SOURCE_MODIFIED=0
PRODUCTION_DATA_MODIFIED=0
DATABASES_WRITTEN=0
REAL_DEVICE_ACCESSED=false
ARCHIVE_SOURCE_MODE=archive-read-only
```
