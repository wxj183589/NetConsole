# Phase 5.4 Ground 稳定性

测试使用 Workspace 的 `test-data/NetConsole/phase54-mixed-20261129`，采集、页面与设备任务使用双协议回环和模拟设备。压测在监听、Raw 写入或解析线程提前退出时立即失败。停止也检查队列和压缩线程，原始数据根未用于写入测试。

| 验证 | 状态 | 结果 |
| --- | --- | --- |
| 30 分钟混合采集 | FAIL | 最后有效采样为 1,054.61 秒，随后健康接口连续超时。接收和 Raw 落盘均为 22,920 条，解析和入库均为 22,160 条，解析队列剩余 760 条。采样期间丢弃和 Raw 写入失败计数均为 0。 |
| 60 分钟混合采集 | NOT RUN | 30 分钟验收未通过。 |
| 75 秒独立停止复测 | PASS | 1,640 条在接收、Raw、解析和入库四阶段对齐。队列清空，压缩线程退出，Electron 退出码为 0，耗时约 2.7 秒，无测试进程残留。 |
| 源码 Electron 重启原隔离根 | PARTIAL | 恢复一个 `RUNNING` Run，40 个 Syslog 文件均为 `PARSED`。21,520 条有 Raw 引用的 WMESH 记录对应 21,520 个不同的文件及行号组合。强制终止和全管线前后逐条核对仍待验证。 |

长测最后采样的 Raw 写入 P95 为 25 ms，Raw 至解析 P95 为 25,851 ms，最后一批数据库操作耗时 12,471 ms。隔离存储约 836 MiB，采集后端 RSS 约 289 MiB。长测关停日志记录约 30 秒。完整查询 P95、Renderer Heap 和长期资源趋势仍待验证。

原始证据位于 Workspace 的 `test-data/NetConsole/phase54-mixed-20261129` 和 `test-data/NetConsole/phase54-stop-check-20261129`，包括 `summary.json`、`metrics.ndjson`、`mixed.ndjson` 与 `electron.log`。本轮模拟设备成功完成 46 次配置读取和 40 次版本读取。
