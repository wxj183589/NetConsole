# D2.4｜Online-MR / AC Mesh-Link 优化

## 边界

Online-MR、AC Mesh-Link Raw 和旧 `mr_raw_mesh` 保持不同语义。本文只记录 AC Mesh-Link 当前链路；没有把 Online-MR 统计冒充完整 AC 归档，也没有触发旧 MESH Catalog 回填。

## 修改

- Link 行先完成批量身份投影，再以实际物理 AP MAC 和原始本地 MAC 集合查询 AP 索引。
- 增加最多 8 个条目的有界 AP 投影缓存；缓存键包括 Site、数据库/WAL 文件签名和排序后的 MAC 集合。

## HZL10 实测

同一只读 Electron 进程的 `/api/ac-management/mesh-links/current?page=1&page_size=50`：旧路径首次约 939 ms；定向 AP 索引后冷读约 470 ms，缓存命中约 327–329 ms。总 Link 266，返回页 50 条。

结果：`PASS`（定向优化），整体链路仍为 `PARTIAL`。D2.2 的 SQLite 冷读基线仍显示 HZL10 约 313–318 ms 的全表扫描；本轮未执行正式或候选数据库索引迁移，因此“候选索引真实收益”是 `NOT RUN`。

## 缓存隔离

静态单测覆盖 Site/源文件签名相关缓存和身份投影；三局点分别启动时未观察到跨站数据串用。真实同进程 A→B→A 因只读启动不允许持久化激活，状态为 `NOT VERIFIED`，不能据此宣称完成全部切换验收。
