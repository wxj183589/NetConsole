# 09 建议与后续路线

本节只给审计建议，不在本轮实施代码、Schema、迁移或数据清理。

## P0：先恢复可治理性

1. 补齐 storage registry：优先 `ground_probe_facts`、LLDP incidents 和 Ground 兼容/迁移表。
2. 让每个 table rule 具有明确 authority、producer、consumer、lifecycle owner、rebuildability、backup/migration policy。
3. 保留 fail-closed：未登记表继续 `UNKNOWN_PROTECT`，不要通过关闭 checker 消除 findings。
4. 为维护脚本的 staging/candidate 路径增加显式 source location/waiver，区分启发式误报和真实运行存储。

## P1：缩短启动关键路径

1. 将启动拆成 `manifest/path/lock`、`upgrade recovery`、`active-site schema check`、`AP identity index`、`Ground repository`、`deferred runtime` 六类可观测 stage。
2. 先做只读兼容检查；需要 backfill/DDL/checkpoint 的维护动作进入受控维护或后台恢复任务，并保留失败关闭、锁和回滚边界。
3. 设定明确 startup budget：超过预算输出诊断而不静默放行；不要通过跳过完整性检查伪造加速。
4. Ground 的首屏/health 所需当前态与 heartbeat/历史恢复分离；恢复从 checkpoint 继续，避免重复全量 replay。

## P1：Quick Ping 恢复

1. 以 SQLite run index/manifest index 作为有限恢复入口，只扫描活动 run、缺失索引或最近保留窗口。
2. 对 manifest 与 SQLite 的冲突输出 typed diagnostic；不要静默以较新 mtime 覆盖业务状态。
3. 把 `.part` cleanup 变为有界、可观测的后台 housekeeping；启动只处理本次活动 run 需要的临时文件。
4. 保留 500 条 UI/内存窗口语义，但不要把“内存最多 500”误写成“磁盘只需读取 500”。

## P2：首查询分页与索引

1. Online MR 增加 session catalog 或等价的 SQLite cursor，按 site/MR/time/status 做 storage-level pagination。
2. MESH catalog 使用 source fingerprint/revision 增量更新；首个页面只读已确认 catalog，backfill 交由低优先级任务并报告 freshness。
3. 为每个 derived projection 记录 source hash、parser/schema version、rebuild timestamp 和 parity status。

## P2：空间治理

1. 做分层容量报告：Raw、compressed raw、archive、SQLite main/WAL/SHM、parsed、aggregate、catalog、metadata、backup/staging。
2. 以 source identity/hash 计算真实重复，而不是基于文件名/目录猜测。
3. 压缩策略先按 workload/恢复 SLA 评估；Ground 保留原件的策略必须与归档 reader 双读通过绑定。
4. 所有回收必须验证：无活动引用、source 已有 READY/可恢复副本、消费者 parity、备份和 rollback；UNKNOWN 永不自动回收。

## 是否需要新存储引擎

目前不需要。SQLite 仍适合 current state、索引和中等规模结构化 facts；Raw 文件适合证据保真。未来只有在以下证据成立时再评估列式/分析引擎：

- SQLite page/WAL/lock 已成为已证实的主要瓶颈；
- storage-level pagination、索引和 lifecycle 已收口仍不能满足 SLA；
- 真实历史分析查询明确需要列式扫描/压缩；
- 新引擎有可回滚、双读、备份和离线重建方案。

## 最小下一步

先做一个只读、隔离、固定数据集的启动分段 benchmark；成功后只修 registry 和观测边界，再决定是否动 Quick Ping/MESH/Online MR 的实现。不要把审计结论直接变成大规模迁移项目。

