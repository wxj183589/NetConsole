# D2.2｜Raw / JSONL / NDJSON 读取优化

状态：`PARTIAL`

## 真实资产事实

九个局点的数据模块并不相同。HZL10 最大，约 23.447 GiB、24,352 文件、4,688 个 NDJSON；宁波12号线约 14.858 GiB、13,472 文件、1,747 个 NDJSON；hzdt-09 约 0.568 GiB、409 文件、68 个 NDJSON。sxl1 只有约 0.033 GiB 且没有 JSONL/NDJSON。

AC Mesh-Link Raw Snapshot 只在 hzdt-09、hzl10、宁波地铁12号线被确认可用，数量分别为 74、4,393、755；Online-MR Snapshot 不等于 AC Raw Archive。

## 读取策略

- 文件盘点采用流式统计，未将大型 Raw、JSONL 或 NDJSON 一次性装入内存。
- Archive Reader 只从 Raw Snapshot 目录获取可用性，不把完整 Raw 解析作为每次页面查询前置动作。
- Raw 数量仅在 `source()` 或 revision 变化后统计，并按目录 `mtime_ns/size` 缓存。
- Link 查询仍返回 Raw reference，不把 Raw 内容复制到公共缓存。
- 旧 MESH 的 Raw/Parsed 继续由其独立目录和 Adapter 管理，不能从 AC Raw 推导不存在的 MR Session。

## 实测变化

对 hzl10 默认时间范围（明显晚于历史 Snapshot）的 Link 请求，优化前重复进行 Raw Snapshot 目录扫描约 115 ms；优化后首次约 4–8 ms，后续约 0.08 ms，并直接返回 `total=0`。历史全范围首查仍约 313–318 ms，随后因查询缓存约 0.08–0.2 ms。

## 未做事项

本轮没有建立完整 Raw 内容索引、没有复制完整 Raw、没有修改采集格式、没有把 JSONL/NDJSON 转成 Parquet/Arrow。对缺少统一模块的局点报告 `NOT AVAILABLE`，不伪造相同模块结果。

