# W293｜MR/MESH 时间语义审计

## 结论

**状态：PARTIAL**。本报告绑定当前远端 `nc-v2` 基线 `722534c1c46fdf6fe509d28e29c75e8b53eadbf4`，仅审计源码、仓库内测试和已同步的 W290–W292 报告；没有访问 Windows 本机或阿叮 Dot 的原始现场文件。该最新提交只改动车辆通信质量跨来源分配验证，不改变本报告涉及的 MR/MESH 时间实现；已纳入基线核对。

阿叮 Dot 提供的事实输入为：1009 条 WMESH 记录中 866 条 `device_time > received_at`，其中 827 条超过 30 秒。本轮不把这个统计判定为数据错误，也不把它直接判定为代码缺陷；代码审计结果是：不同 V2 时间链路对同类偏差采用了不同策略，且有可复现的查询排序/分页风险，必须用脱敏样本进行核证。

## 审计范围与证据

| 范围 | 当前实现 | 证据 |
|---|---|---|
| WMESH 实时 Syslog | 解析设备时钟，同时保留 `receive_time`；时钟偏差达到 5 秒即降级为接收时间事件 | `src/netconsole/services/local_network_services/wmesh_event_parser.py:81-89,239-256`; `src/netconsole/services/ground_unattended/syslog_runtime.py:2873-2911,3000-3045,3190-3217` |
| Online MR raw block | 保存 `collector_time`、`device_time`、`device_clock` 和 `time_source` | `src/netconsole/services/rail_transit/online_mr_diagnosis_parser.py:200-252,575-611,631-770` |
| Online MR 对齐 | 以 `time_sync_samples` 计算固定偏移/线性漂移，主要用于外部 fping/iPerf 时间映射 | `src/netconsole/services/online_mr/session_time_alignment.py:19-150`；`src/netconsole/services/online_mr/query_service.py:2775-2952` |
| MESH 离线日志 | timestamp 为无时区 `datetime`；`timestamp()` 依赖进程本地时区 | `src/netconsole/parsers/mesh_log_parser.py:26-30,351,713-725` |
| WMESH 列表/监控 | 列表按 `receive_time`；监控和 Raw 查询部分按 `event_time/device_time` | `src/netconsole/repositories/ground_unattended_repository.py:5695-5808`; `src/netconsole/services/ground_unattended/monitoring.py:138-151`; `src/netconsole/services/ground_unattended/raw_query.py:1817-1828` |
| 现有回归 | 覆盖迟到 Raw、偏移计算和重建，但没有 30 秒以上偏差及跨来源全局排序断言 | `tests/test_d31_online_mr_late_raw.py:136-229`; `tests/test_online_mr_time_alignment.py` |

## 时间字段实际流向

### WMESH 实时 Syslog

1. `WmeshRealtimeParser.parse(raw_text, receive_time)` 从日志正文抽取设备时间，并沿用 `receive_time.tzinfo` 生成 ISO 字符串。该解析器不校验设备时钟是否晚于接收时刻，也不在解析层标记时钟质量。
2. `SyslogRuntime._quality` 计算 `receive_time - device_time`：绝对偏差 `>= 5_000 ms` 返回 `CLOCK_OFFSET`；相邻偏差变化 `>= 60_000 ms` 返回 `CLOCK_JUMP`。
3. `_process` 在质量为 `CLOCK_OFFSET/CLOCK_JUMP` 时将 `event_time` 设为 `receive_time`，但仍保留 `device_time` 和 `clock_offset_ms`，Raw 继续先写入。
4. 因而，如果阿叮统计对应的是这条新 V2 Syslog 路径，827 条超过 30 秒的记录预期应落为 `CLOCK_OFFSET`，事件时间应回退到接收时间；这个结论尚未用脱敏样本执行核验。

### Online MR/MESH 离线解析

1. `OnlineMrRawBlockSplitter` 对标准 block 头和 RX block 保存采集时间；RX block 另外保存 `clock_collected_at`。
2. `_write_time_sync_sample` 把设备时钟减采集时钟写入 `time_sync_samples`。
3. `_write_main_link_samples`、`_write_channel_busy_records`、`_write_interface_rate_samples` 写入设备时间和采集时间；查询层的时间候选通常优先 `device_time/device_clock`，再取 `collector_time`。
4. `SessionTimeAlignment` 能对外部 fping/iPerf 做设备时间映射，但本轮没有发现它将内部 main-link/channel-busy/radio-statistics 的异常设备时钟统一拒绝或替换为接收时间的代码。
5. `_write_radio_statistics_samples` 即使存在 `device_clock` 仍写入 `time_source="collector_prefix"`，与同一解析器对 main-link/interface-rate 的 `device_clock` 标记不一致。

### 离线 MESH 日志及跨平台时区

`mesh_log_parser.py` 的 timestamp 正则不含时区；`_parse_datetime` 返回 naive `datetime`。`MeshLogRecord.sample_time_epoch_ms` 调用 naive datetime 的 `.timestamp()`，它使用运行环境本地时区。`make_imported_file` 也使用 `datetime.fromtimestamp(stat.st_mtime)`。因此同一无时区日志在 Linux/Windows 不同系统时区下可能产生不同 epoch 或排序；这不是现场样本已证实的错误，但属于必须用跨平台 fixture 复现的风险。

## 缺陷与核证项

### T293-01｜Online MR 未来设备时间可进入时间查询主序列

- **状态：VERIFIED（源码行为）；现场影响 NOT VERIFIED。**
- **路径：** `online_mr_diagnosis_parser.py:651-695` 写入 `device_time`；`query_service.py:2775-2952,2975-2989` 的时间表达式优先 `device_time/device_clock`；`query_service.py:3209-3234` 的最新指标时间使用 `MAX(COALESCE(device_time,...))`。
- **复现条件：** 构造一个 raw block，`clock_collected_at=10:00:00`、设备时钟为 `10:00:31`，并写入 main-link/channel-busy；再用业务时间窗口查询或读取 latest metric。当前源码没有与 WMESH 实时路径相同的 `>=5s` 拒绝/回退门槛，设备时间可能成为未来边界。
- **现有测试：** `tests/test_d31_online_mr_late_raw.py` 验证迟到 Raw 及偏移保存；`tests/test_online_mr_time_alignment.py` 验证对齐数学。
- **缺失测试：** 设备时间晚于采集时间 5/30/60 秒时，内部指标的时间来源、`latest_metric_time`、时间分页和 UI 时间轴必须有明确断言。
- **修复建议：** 先由 ROG/阿叮确定 Online MR 的时间策略：保留设备时间并显式标记，或在超阈值时改用采集时间；不要直接复用 Syslog 的 5 秒阈值而不核对业务。无论选择哪种策略，需同时保留原始 `device_clock`、`collector_time`、偏差和来源。
- **影响：** History/时间轴、分页边界、最新指标、车辆通信质量跨来源对齐可能受影响。

### T293-02｜Online MR timeline 不是跨来源全局排序

- **状态：VERIFIED（源码行为）；现场影响 NOT VERIFIED。**
- **路径：** `query_service.py:3134-3207` 分别按 `analysis_events`、`switch_history_events`、`switch_realtime_events` 排序后追加到同一个 `rows`，返回前未按统一时间键重新排序。
- **复现条件：** 让 analysis event 时间晚于 switch history 时间，或反过来；调用 `/api/online-mr/sessions/{id}/timeline`。返回顺序随来源追加顺序而不是全局时间顺序。
- **现有测试：** 有 Online MR API/查询和 timeline 测试，但本轮未执行，且未找到明确的跨三表交错时间断言。
- **缺失测试：** 三来源交错、同时间稳定 tie-break、分页 limit/offset 跨来源连续性。
- **修复建议：** 在查询层建立统一的可比较时间键并 merge/sort 后再分页；保留来源和原始时间，不把无法解析时间伪造成成功排序值。
- **影响：** 历史回放、切换事件与分析事件的先后关系、分页连续性。

### T293-03｜无时区时间与本地 epoch 依赖

- **状态：VERIFIED（源码行为）；现场影响 NOT VERIFIED。**
- **路径：** `mesh_log_parser.py:713-725` 产生 naive datetime；`mesh_log_parser.py:351` 调用 `.timestamp()`；`mesh_log_parser.py:422-429` 使用 `fromtimestamp`。
- **复现条件：** 在不同 `TZ`/Windows 时区下对相同日志运行 parser，比较 `sample_time_epoch_ms`、导出排序和查询窗口。
- **现有测试：** parser 语法/业务测试存在；没有跨时区相同输入的 epoch parity 测试。
- **修复建议：** 先从真实协议样本确认日志时区；协议没有时区时，在 Session/Source 元数据中明确解释并固定转换规则，禁止在不同消费者各自隐式使用本地时区。

### T293-04｜Ground WMESH 查询按接收时间，其他消费者按事件/设备时间

- **状态：VERIFIED（源码行为）；是否违背产品契约 PARTIAL。**
- **路径：** `ground_unattended_repository.py:5732-5742,5784-5794,5798-5805` 的列表、身份列表和 latest 均过滤/排序 `receive_time`；`monitoring.py:138-151` 和 `raw_query.py:1817-1828` 使用 `event_time/device_time/receive_time` 回退链。
- **复现条件：** 两条记录的 `receive_time` 顺序与 `event_time` 顺序相反，调用 Ground 列表、监控和 Raw 查询接口比较结果。
- **修复建议：** ROG/产品负责人明确每个接口的时间语义：接收窗口、事件窗口或双窗口；API 字段中同时返回两者，不要让同一“历史查询”名称在不同消费者隐式选择不同字段。
- **影响：** 分页重复/遗漏、实时监控与历史页面顺序不一致。

### T293-05｜WMESH 实时路径已有偏差降级，但尚无现场样本核验

- **状态：PARTIAL。**
- **证据：** `syslog_runtime.py:3190-3217` 的 5 秒阈值，以及 `3000-3025` 的事件时间回退；Raw 仍保留 `device_time`、`receive_time`、`clock_offset_ms`。
- **缺失：** 阿叮 1009 条样本的原始字段、解析入口、设备时区、`data_quality` 分布和落库后的 `event_time_source`。
- **要求：** 以脱敏副本验证 827 条是否落为 `CLOCK_OFFSET`/`RECEIVE_TIME`，另核对是否来自 Online MR 离线表而非 Syslog 实时表。

## 现有测试与缺失证据

| 能力 | 现有资产 | 本轮状态 |
|---|---|---|
| 偏移数学 | `tests/test_online_mr_time_alignment.py` | CODE/TEST 资产存在；未执行，因环境缺 pytest |
| 迟到 Raw | `tests/test_d31_online_mr_late_raw.py` | 代码审阅 VERIFIED；没有运行证据 |
| WMESH 设备时间解析 | `tests/test_ground_unattended_foundation.py`、Syslog 相关测试 | 覆盖存在；未证明 30 秒异常样本 |
| 真实 MR/MESH Golden | `tests/golden/` 当前 README 只登记 device_inventory；无 MR/MESH Golden manifest | NOT VERIFIED |
| Windows/Linux parity | 无本轮跨平台实机证据 | NOT VERIFIED |

## 交接结论

先由阿叮 Dot 用脱敏样本确认异常来源及时间契约，再由 ROG 决定 Online MR 与 Ground WMESH 是否统一时间策略。T293-01、T293-02、T293-03、T293-04 应拆成定向测试/契约任务；本轮不修改生产代码，避免在未核证协议时擅自“校正”现场时间。

