# HZL10 Ground 真实回放性能记录

## 测试边界

本报告只记录真实 HZL10 备份和只读归档服务，不用合成数据替代真实性能。未执行采集、迁移、VACUUM、checkpoint 或源目录写操作。

## 数据规模基线

| 项目 | 实测 |
| --- | ---: |
| 文件数 | 11,149 |
| 总字节 | 23,454,267,414 |
| `index.sqlite` | 6,380,621,824 bytes |
| Heartbeat 样本 | 11,279,774 |
| Timeline 记录 | 11,485,833 |
| Syslog 行 | 592,276 |
| AC snapshot | 282,361 active；358,870 SQLite |
| MESH 事件 | 297,397 |
| Ground events | 616,533 |
| Quick Ping | 0 |

全量流式审计耗时 405.64s；JSON 错误为 0。该耗时是一次性审计基线，不是产品启动耗时。

## 只读归档服务查询

测试机：当前 Windows 开发机；Python `.venv`；SQLite immutable read-only。每个进程内第一组作为 cold-process，第二组作为同进程 warm-process；服务本身不做无界内存缓存。

| 查询 | cold | warm | 返回 |
| --- | ---: | ---: | --- |
| 24h latest / 1m | 1,506.0 ms | 1,550.8 ms | 20 points / 430 events |
| 7d / 1m | 3,353.6 ms | 3,315.6 ms | 4,424 points / 1,000 events |

7d 结果返回 4,424 个聚合/状态点和 1,000 个事件；服务仍有 10,000 点上限和前端 6,000 点请求上限，并不表示已把 11.2M 原始样本全部加载到 Renderer。时间桶汇总后 First/Min/Max/Last 覆盖到查询区间末端，避免首批行截断造成时间轴只显示前段。

## 查询计划与内存边界

- 已对 raw file、Ping summary、MESH event 和 Quick Ping 表执行 `EXPLAIN QUERY PLAN`，未执行写入型优化。
- Renderer adapter 使用 AbortSignal 和 60s query timeout；前端既有有界缓存上限为 12 个条目/50,000 点。
- 页面按当前查询返回点数绘图；原始证据通过引用按需定位，不复制完整备份到内存。

## 未完成性能项

| 项目 | 状态 |
| --- | --- |
| Renderer RSS | NOT VERIFIED |
| Python Backend RSS | NOT VERIFIED |
| 磁盘读取量 | NOT VERIFIED |
| 真实查询取消耗时 | NOT VERIFIED；已保留取消链路 |
| 30 天真实覆盖 | NOT VERIFIED/不可用；源数据不足 30 天 |
| Raw 逐记录高精度放大 | PARTIAL；当前主要走 SQLite summary |

## 结论

当前实现满足“归档根只读、按范围查询、有界返回、事件独立返回”的安全性能底线；7d 查询仍有约 4.0s backend 服务时间，并在 6,000 点处截断。进一步优化应优先增加时间索引/分桶查询和真正的按可视窗口高精度 Raw 读取，不能通过一次性加载全目录解决。
