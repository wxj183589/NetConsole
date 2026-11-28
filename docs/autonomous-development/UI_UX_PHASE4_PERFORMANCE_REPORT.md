# Phase 4 性能记录

同机，三组分别启动五次独立 Electron 和 Backend 进程。复用相同源码启动方式。这里的冷启动指新进程，操作系统缓存未清除。P95 使用最近秩，五次测量下等于最大值。

| 根 | 启动器就绪 P50 / P95 / 最大 | Electron 至交互 P50 / P95 / 最大 | Backend 健康 P50 / P95 / 最大 |
| --- | --- | --- | --- |
| 空根，启动后为演示局点 | 9.48 / 10.27 / 10.27 s | 5.17 / 5.94 / 5.94 s | 4.68 / 5.48 / 5.48 s |
| HZL9 | 9.55 / 10.00 / 10.00 s | 4.97 / 5.40 / 5.40 s | 4.45 / 4.89 / 4.89 s |
| HZL10 | 9.04 / 9.47 / 9.47 s | 4.81 / 4.96 / 4.96 s | 4.31 / 4.42 / 4.42 s |

启动器计入源码开发工具预热，Electron 与 Backend 数值来自应用启动日志。Phase 3 的 5.78 秒仅为单次观察，缺少同一实验条件下的五次前测。SQLite 初始化和首页请求缺独立的逐轮对齐计时。

| HZL10 SQL 只读样本 | 启用现有索引 P50 | 禁用索引对照 P50 | 计划 |
| --- | ---: | ---: | --- |
| Ground MESH 50 行 | 121.642 ms | 1,076.866 ms | 搜索局点覆盖索引，临时排序 |
| Ground Ping 50 行 | 223.878 ms | 217.731 ms | 索引搜索和临时排序，未显示收益 |
| Heartbeat 50 行 | 0.043 ms | 0.055 ms | 局点索引搜索和临时排序 |
| Online MR 最近会话 50 行 | 0.058 ms | 未对照 | 扫描计划，此样本可从表尾很快命中，不能代表稀疏会话 |

前三组各五次，验证两计划逐条返回相同的主键顺序。禁用索引只用于测量，未修改 SQLite Schema。两条历史回放测试的分页请求使用现有游标。

混合压力采样在独立演示根执行 1,802 秒，共 390 次采样。循环切换 Ground 实时与回放、日志、任务、设备管理和 FIT-AP，并查询日志。1,632 个 API 请求，未记录 HTTP 或 Renderer 异常。SQL 响应计时累计 11.10 秒，Renderer JS Heap 为 24.6–70.5 MB，末次 46.1 MB，Renderer TaskDuration 累计 88.23 秒。压测期间源码工作树有改动，采集关闭。真实高频采集、连续绘图、已派发任务队列积压和进程总体 CPU、内存尚未测量。

冷启动数据（Workspace 路径 `reports/tests/legacy-ui-ux-phase4/cold-results.json`） · SQL 明细（Workspace 路径 `reports/tests/legacy-ui-ux-phase4/sql-plans.json`） · 混合采样（Workspace 路径 `reports/tests/legacy-ui-ux-phase4/soak-results.json`）
