# D24 转换准备方案（只读）

状态：**仅完成盘点与准备建议，未执行 D25 转换，未写入正式 V2**。

## 先决条件

1. 由 Dot 复核 `D24_TASK_STATUS.json`、`D24_PRIVATE_MANIFEST.jsonl` 与本报告，并确认源快照稳定。
2. 对 `UNVERIFIED` SQLite 资产取得无活动写入、无 WAL/SHM 风险的可审计快照；不要把 immutable 模式当作自动包含 WAL 最新内容。
3. 以 schema/字段/聚合时间窗口复核资产类型；UNKNOWN 和多重命中不得自动映射。
4. 为 D25 建立独立映射表和最小 fixture；禁止把完整真实数据复制进测试或 Git。

## 推荐转换顺序

`Raw/Facts/History` 证据核对 → 设备/AC/FIT-AP 主体映射 → Syslog/LLDP/Heartbeat/Quick Ping → MESH-MR/光衰 → 历史 Tasks → 去重与时间一致性审计 → 仅在明确授权下写入候选库。

## 不应自动化的事项

- 不按 `backups/runtime/staging` 目录名直接当作业务数据。
- 不覆盖生产/V2 数据，不回写源根，不删除旧资产。
- 不把 D25 文件名线索当作 D24 归属，不猜测设备身份或网络地址。
- 不在有活动边车、WAL/SHM 或前后元数据不一致时宣称数据完整。

## 当前风险

- 本批次有 3 个文件未得到完整 SHA-256 证据，0 个文件元数据不稳定，152 个 SQLite 候选未完成 immutable 结构核验。
    - 旧 D24 重试进程曾处于无产出运行状态；已确认属于本任务并停止，未让它覆盖本次报告。
