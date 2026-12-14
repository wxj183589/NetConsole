# D2.4｜History V2 真实归档数据接入

## 修改

`GroundArchiveHistoryV2Service.from_environment()` 现在可从完整数据根或 `sites` 根解析站点归档目录，也可直接接受包含 `index.sqlite` 的站点归档根。Router 使用请求活动 Site，不再固定 `hzl10`。可用时间范围使用按时间索引的边界查询并做有界进程缓存。

## 真实 HZL10 证据

来源：`D:\NetConsoleData.pre-1.5.24-20261209\sites\hzl10\files\rail_transit\ground_unattended\index.sqlite`，只读。

- ping summaries：563,701；AC snapshots：358,870；WMESH events：297,397；events：616,533。
- 真实时间窗约为 2026-11-20 至 2026-11-28，具体模块范围不同。
- `metadata`：同一 Electron 实例首次约 155 ms，返回 `source_mode=archive-read-only`、`site_id=hzl10`。
- 24 小时、四指标、1 h 分辨率：约 1.20 s，12 个 points、430 个 events，HTTP 200。
- 更大完整时间窗曾约 29.5 s；这仍是大范围扫描瓶颈，不能隐藏或宣称已解决。

归档 API/Adapter 接入真实数据：`PASS`；Renderer 视觉截图和用户可见图表完整回放：`NOT VERIFIED`。本轮未执行归档库写入或索引迁移。canonical DB 与 WAL/SHM 的历史写入归因仍受 B-009 约束。
