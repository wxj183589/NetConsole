# Phase D1.0｜HZL10 地面无人值守真实数据回放验收

## 总结

**PARTIAL**。

本轮已把地面无人值守 V2 接入 HZL10 真实历史备份的独立 `ARCHIVE / READ ONLY` 链路，并通过真实 Electron 完成 7 天历史、多 Track、事件证据、回放、布局和合成模式回归。不能报告为完整 PASS，原因是源数据没有 Quick Ping、没有 30 天覆盖，Renderer/Backend 内存和磁盘读取量尚未实测，Raw 逐记录高精度放大仍是部分实现。

## 已验证

- 11,149 个文件、23.45GB 备份完成清单、结构、时间语义和质量审计。
- `index.sqlite` immutable read-only 打开成功；没有 WAL 写入、迁移、VACUUM、checkpoint 或源文件修改。
- Heartbeat/Ping、Ping 丢包、MR 状态、MESH 事件/状态、Ground event 通过独立归档服务返回。
- 普通 Ping/Heartbeat alias 归一为唯一 `ping_rtt`；Quick Ping 不与普通 Ping 合并。
- 真实归档服务和 Renderer adapter 的定向契约测试通过；7 天真实归档查询返回 4,424 个点、1 个缺口和 1,000 个事件。
- Electron 1309×780、1600×900、1920×1080 均实测第一条 Track Y=235px、5 条 Track、横向溢出 0px。
- 真实事件点击可回到 `index.sqlite` 事件记录引用；MESH 保留 `raw_file_id + raw_line_number` 引用格式。
- 回放播放/暂停/速度选择、回到起点、时间范围共享、Track 放大/高度拖动/折叠和切回合成 Live 已验证。

## 未覆盖或受限

| 项目 | 状态 | 说明 |
| --- | --- | --- |
| Quick Ping | NOT AVAILABLE | 备份无 `quick_ping` 文件，SQLite 相关表均 0 行 |
| 30 天 | NOT AVAILABLE | HZL10 备份有效时间约 8 天 |
| Raw 逐记录高精度放大 | PARTIAL | 当前图表主要使用 SQLite summary；Raw 引用保留但未全量加载 |
| 连续 gap interval | PARTIAL | null 点可表达，但连续空桶尚未独立生成区间带 |
| Renderer/Backend 内存 | NOT VERIFIED | 本轮未用性能采样器采集 RSS |
| 查询取消实测 | NOT VERIFIED | AbortController 链路存在，真实长查询取消未单独计时 |

## 测试证据

```text
Python archive contract: PASS (3 passed)
Renderer targeted tests: PASS (17 passed)
Renderer vue-tsc -b: PASS
Electron real archive layout/interactions: PASS for covered scope
Real backup source modification: 0
Production data modification: 0
Database writes: 0
Real device access: false
Commit: NOT CREATED (user explicitly prohibited)
Push: NOT RUN (user explicitly prohibited)
```

详细数据清单见 [37](37_HZL10_GROUND_DATA_INVENTORY.md)、结构映射见 [38](38_GROUND_DATA_SCHEMA_MAPPING.md)、设计见 [39](39_GROUND_ARCHIVE_REPLAY_DESIGN.md)、性能见 [40](40_GROUND_REPLAY_PERFORMANCE.md)、Electron 证据见 [41](41_GROUND_REPLAY_ELECTRON_ACCEPTANCE.md)。

## 下一步

1. 若要达到完整 PASS，先取得包含 Quick Ping 的授权备份或明确将其列为数据缺失验收项。
2. 增加按可视窗口读取 Fleet Ping Raw 的高精度模式，并生成连续缺口区间，不改变 Raw。
3. 在隔离 Electron 运行时采集 Renderer RSS、Backend RSS、磁盘读取量和真实取消耗时。
