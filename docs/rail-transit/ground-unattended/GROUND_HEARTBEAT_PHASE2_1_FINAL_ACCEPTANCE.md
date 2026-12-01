# Ground Heartbeat Phase 2.1 阶段验收

状态 PARTIAL。GitHub main 未同步，专项分支保留。`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。

| 验收项目 | 结果 |
| --- | --- |
| Renderer 内存根因 | PARTIAL。已修复停用图表资源释放和指针触发重绘，剩余进程工作集增长待定位。 |
| 两轮 60 分钟长稳 | FAIL。两轮均跑满，工作集仍增长，第一轮后端早于定稿。 |
| Raw 自动恢复 | PARTIAL。四个真实进程退出点通过，磁盘断电和压缩登记中断待验。 |
| 状态投影恢复 | PARTIAL。探测样本事务恢复和逐 ID 对账通过，运行中 Raw 写失败仍可能遗留内存计数。 |
| 事件投影恢复 | PARTIAL。样本事件可幂等恢复，周期调度事件沿用原生命周期写入。 |
| 压缩队列单次停止 | PASS。100／400／800 IP 首次停机后均无持久化待压缩分段。 |
| SQLite 并发 | PASS。隔离 WAL 与有界锁等待回归通过。 |
| CSV 原生另存 | PASS。实际保存、取消、覆盖和 7,080 条逐 ID 核验。 |
| JSON 原生另存 | PASS。实际保存、取消、覆盖和 7,080 条逐 ID 核验。 |
| 历史 Run 往返 | PARTIAL。隔离回放通过，HZL10 副本无心跳原始分段。 |
| Electron 双分辨率 | PASS。隔离源码视口和操作截图已保留。 |
| Full Gate | 代码候选 `395ba05d` 的 Functional Full Gate 10 个套件通过。 |

[缺口盘点](../../investigations/GROUND_HEARTBEAT_PHASE2_1_GAP_AUDIT.md) · [内存](GROUND_HEARTBEAT_PHASE2_1_RENDERER_MEMORY_REPORT.md) · [恢复](GROUND_HEARTBEAT_PHASE2_1_RECOVERY_REPORT.md) · [压缩与 SQLite](GROUND_HEARTBEAT_PHASE2_1_COMPRESSION_SQLITE_REPORT.md) · [导出](GROUND_HEARTBEAT_PHASE2_1_EXPORT_ACCEPTANCE.md) · [历史](GROUND_HEARTBEAT_PHASE2_1_HISTORY_ACCEPTANCE.md) · [性能](GROUND_HEARTBEAT_PHASE2_1_PERFORMANCE_REPORT.md) · [Electron](GROUND_HEARTBEAT_PHASE2_1_ELECTRON_ACCEPTANCE.md)

## 代码候选门禁

`395ba05d618723eb7dbfd229b3537d55377e0e6d` 对比 Phase 2 基线 `9dd22b19`。Python 6,079 通过、3 跳过，Renderer 1,702 通过，Electron 343 通过，Main Contract 12 通过，Architecture 12/12，文档 22 通过。两个布局门禁、TypeScript、源码构建、Ruff 和 Git Diff 通过。原始日志位于 Workspace `reports/tests/ground-heartbeat-phase21/full-gate-395ba05d.log`。

阶段验收仍为 PARTIAL。凌晨 03:00 自动重启策略未完成独立的端到端验收。800 IP 的压力检查覆盖 Fleet、Raw、SQLite 汇总与压缩，业务状态和事件回调另有定向恢复测试。双分辨率结果来自隔离源码 Electron，COM 实机延期。
