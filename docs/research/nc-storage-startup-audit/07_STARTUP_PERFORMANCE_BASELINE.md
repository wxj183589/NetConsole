# 07 启动性能基线

## 状态

本轮启动性能基线：`PARTIAL`。

没有在当前正式/长期真实开发数据根上启动 5 轮 cold/warm 实测，也没有复制完整数据根构造替代基线。原因是本任务要求只读、禁止改变现有用户工作区，且当前环境未提供一个已授权、与真实规模等价的隔离启动根。以下历史数字均标明原始口径，不冒充本轮复测。

## 可引用历史结果

| 测量 | 数值 | 可用于什么 |
| --- | --- | --- |
| HZL9/HZL10 暖缓存新进程启动 | 各 5 次；HZL10 交互时间 P50 `5.12 s` | 说明近期启动优化有效，提供历史量级 |
| Phase 2 对照 | HZL10 交互时间 P50 `16.40 s` | 历史前后对比 |
| Ground SQL synthetic | 60 次迭代；Quick Ping query P95 wall `2.586 ms` | 说明隔离库常规查询量级 |
| Ground Heartbeat synthetic/回环 | 800 IP 汇总刷新 P95 `434.091 ms`，最大 `6095.569 ms` | 说明高负载汇总尾延迟，不是启动 |
| Ground Storage V2 离线回放 | 3,536 次有效探测 P95 `7.62 ms` | 说明一次性 facts 回放，不是实时/启动 |

来源：`docs/CHANGELOG.md:82-86`、`docs/investigations/local-dev-hardening-20261115/GROUND_SQL_DEEP_PROFILE.md`、`docs/rail-transit/ground-unattended/GROUND_HEARTBEAT_PHASE2_1_PERFORMANCE_REPORT.md`、`docs/rail-transit/ground-unattended/STORAGE_V2_REPORT_FACTS.md`。

## 当前可观测性

| 观测点 | 现状 | 缺口 |
| --- | --- | --- |
| Electron Main | `StartupTimeline` 记录 app ready、Backend milestones、navigation、DOM、mounted、interactive | 未拆 Python build 内部成本；未统一记录磁盘 bytes/锁等待 |
| Backend stages | `electron_runtime.py` 输出 paths、lock、manifest、listener、application building/built/ready | `application_building` 是大桶；服务构造、数据库、manifest 扫描未分段 |
| Startup SQL | `NETCONSOLE_STARTUP_SQL_PROFILE=1` 输出 SQL count、SQL ms、slowest SQL | 不含目录扫描、Python 文件 I/O、SQLite page/cache 命中；需与阶段日志关联 |
| Renderer | interactive 标记和部分 process metrics | 未形成首屏 API/paint/CPU/RSS 的同一 5-run 数据集 |
| 数据容量 | 既有报告有局部副本的 file/table 统计 | 不是当前所有局点；没有本轮正式根盘点 |

## 建议的下一轮安全测量协议

仅在用户明确提供/授权隔离运行根后执行：

1. 使用现有测试根或用户提供的只读副本，不复制完整正式数据根；记录数据集 manifest、文件数、字节、SQLite page/WAL/SHM 和表行数。
2. 运行 cold cache、warm cache 新进程各 5 次；每次保存 Electron stage、Backend stage、SQL profile、Python process metrics、Renderer milestones。
3. 分别测量空根、小 fixture、代表性 Ground/MESH/Online MR 规模，保持无设备/无凭据/无网络。
4. 把 `Database.initialize`、Quick Ping restore、Ground index、MESH backfill、Online MR list 单独做隔离 micro-benchmark，避免只看总 startup。
5. 以 P50/P95/max、读字节、文件数、SQL count/ms、锁等待和 RSS 输出；任何数据缺失标 `NOT VERIFIED`。

## 基线结论

历史结果已证明“启动性能可改善”，但不能回答当前版本的瓶颈归因。当前最重要的工作不是重跑任意次数，而是先把 `application_building` 分解成可测的 storage phases，并在安全隔离数据上完成同口径五轮测量。

