# Phase UI-4 MESH 分析

状态 **PARTIAL**。新增分析上下文右栏，直接读取当前会话及时间轴选择。原始日志、图表、窗口查询、分页和导出继续走既有工作台与 API。

| 验收项 | 状态 | 证据 |
| --- | --- | --- |
| 真实数据与右栏 | PASS | 隔离验收副本载入 7 个存量会话。真实 Electron 选中会话并打开、关闭右栏。1920×1080 与 2560×1440 截图位于 Workspace `reports/tests/ui-4`。 |
| 定向回归 | PASS | Renderer TypeScript、MESH Renderer 70 项与 Python API 14 项通过。 |
| 主链路样本右栏 | PASS | 集成分支连接主链路监控的现有选中样本。Electron 加载存量会话后显示样本时间、对端 AP、站点和区间。MESH 行为和工作台 102 项回归通过。双分辨率证据见 `mesh-sample-*.png`。 |
| 专业分析组合 | PARTIAL | 最终集成版在存量会话打开主链路监控。RSSI、CPU、内存、TxBusy、RxBusy、Rate、Noise、Retry、GARP、MulJoin 图表均完成渲染。修改时间窗后，5 个已加载图表使用同一开始时间。原始日志 tail 返回 100 行。110,058 条链路的 Excel 文件经真实任务生成和下载，45,799,792 字节及 SHA-256 一致。副本中最大单会话 113,074 条，分段分页和百万级单源性能仍待复验。 |
