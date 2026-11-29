# Phase 5.5 Ground 稳定性

隔离源码 Electron 使用 50 列车、100 MR、200 Heartbeat 目标、回环 Syslog TCP 和 UDP、Quick Ping、历史查询、导出及模拟设备任务。测试数据保存在 Workspace 下的任务专属测试根。

75.14 秒预检通过。四阶段均为 1,680 条，停止后解析队列为零，压缩线程退出。原始文件在 `test-data/NetConsole/phase55-mixed-preflight-20261129`。

第一候选完成 1,830 秒混合运行。停止后接收、落盘、解析和入库各 39,960 条，停止操作耗时 0.647 秒，压缩线程退出。对账覆盖 40 个注册文件及其行数、字节数和 SHA-256，所有 Raw 均匹配业务时间轴，SQLite 完整性检查通过。旧检查点实现仍留下 20 个 `PENDING_RECOVERY` 标记，检查点修复后的独立长测另行记录。

含检查点修复的候选完成 1,830 秒，UDP 36,600 条、TCP 3,320 条。接收、落盘、解析和入库各 39,920 条，停止操作耗时 1.192 秒，数据库和 Parser 队列均排空，压缩线程退出，Electron 退出码为 0。40 个注册 Raw 文件全部为 `PARSED`，共 39,443,804 字节，与注册摘要一致。所有 Raw 匹配时间轴，36,600 个 WMESH 引用无重复，SQLite 完整性检查通过。

逐条对账使用 Workspace `temp/analysis/phase55_ground_reconcile.py`，脚本只接受带所有权记录的 Phase 5.4/5.5 隔离测试根。测试证据见 `test-data/NetConsole/phase55-final-30m-20261129`。

60 分钟扩展采集达到 3,600 秒。Ground 停止后四阶段均为 78,520 条，队列清空且压缩线程退出。40 个 Raw 文件合计 77,624,334 字节，均为 `PARSED`，摘要符合注册记录。UDP 71,980 条与 TCP 6,540 条均匹配时间轴，WMESH 引用无重复，SQLite 完整性检查通过。应用退出阶段后端收到关停请求，但未在 30 秒内发出完成信号，Electron 随后终止后端。本轮整段验收为 **FAIL**，故障位于应用关停阶段，具体阻塞组件尚未明确。原始证据见 `test-data/NetConsole/phase55-final-60m-20261129`。
