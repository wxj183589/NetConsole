# NetConsole V2-A｜性能基线与测量边界

**本轮实测两个产品 Python 解析入口和隔离 History V2 读接口。** 日期 2026-12-18。审计锁定 main `997037d270301037cef49354e115b9f97dfe5dd4`；下列旧试验在各自 SHA 上，绝不合并成 main 的性能。CPU AMD EPYC 9V45、Linux 6.18.64 x86_64、CPython 3.13.5；不是用户的低配 Windows。

## 1. 产品解析，本轮新测

使用 `bench.py` 固定生成的 256 条合成输入，各自在独立 Python 进程预热后执行 180 轮；P 值是每批墙钟的 nearest-rank；CPU 是每批进程时间均值；吞吐按输入条数。完整输出比较和 JSON/SHA 序列化在计时之外。RSS 是单进程全生命周期高水位，包括导入及校验，不能当作函数独占内存。输出大小为规范化 JSON，不是网络载荷或数据库体积。

|入口|输入/输出字节|结果|P50 / P95 / P99 毫秒每批|CPU 毫秒每批|输入条/s|RSS KiB|
|---|---:|---|---:|---:|---:|---:|
|parse_mesh_link_table|42,108 / 378,682|240 条保留，20 项诊断（不要求两数之和等于输入数）|4.736 / 5.271 / 7.687|4.827|52,999|94,072|
|WmeshRealtimeParser.parse|35,946 / 75,282|256 个槽位中 192 个非 None|1.282 / 1.567 / 3.088|1.351|189,593|93,684|

两者分别 46,080 调用输入行，非 46,080 条不同真实消息。MESH 完整输出 SHA-256 `c472406fbfb096c67b35bac758572ed3fbd5d01888c2dfabcb0d3f899f3e8e23`；Syslog `5b21576aa7a7693b379ea230097b89bdd447b3f86dcf71d57d03b25d84f011d9`。仅内存解析：不测网络、写原件、SQLite、重启、丢包或界面，不可用这些数字判定低配原始落地达标。脚本强制 TEST 数据根；首次未配置 TEST 根被软件正确拒绝，修正隔离路径后两项完整执行。

## 2. 历史资料（不是本轮复跑）

|证据、版本、输入|已测|不得外推|
|---|---|---|
|8.6 `46bd41dd`；固定杭州9号 89,198 条历史 Quick Ping JSON + 3,934 条 TCP Syslog，双 ZIP 91,810,420 B|验证→隔离重建→持久发布 9.048 / 8.874 s；CPU 9.005 / 8.835 s；约 10,293 / 10,495 条/s；28,384 / 28,408 KiB RSS；产物 131,584,000 B 相同 SHA|只有两次重建，不报 P95/P99；不含本次导出、网络、Windows 或 GUI。|
|同检查点；每来源 100 次首 100 行页面读取，含整库摘要|Ping 85.014/96.511/111.253 ms，Syslog 84.562/91.841/111.203 ms（P50/P95/P99）。独立剖析：两页 205.62 ms，内部 SQL 与投影约 3.06 ms|主耗时不等于 SQL；不可取消摘要校验来提速。|
|8.6 `ef62e064` 合成双源；同一隔离布局 1万/10万/100万/120万条|重建分别 1.506 / 8.634 / 78.922 / 91.391 s；最大组 RSS 94,912 KiB；逐轮重复重建与摘要对照|与真实数据分开；不是实际业务迁库、原生 Windows 或完整 History V2。|
|8.6 `b8ae8de9`；34 段历史 Heartbeat 原字节，74,347 条记录，四分包|原始及解码长度、摘要、行数均对照。104,268,075 B 存储，205,003,407 B 解码|不是链路原帧；1,633 条记录含缺口声明，不等于丢包数；未证实真实 Heartbeat SQLite 或界面回放。|

来源：8648-real-heartbeat-and-rebuild-DevStatus.md / 8648-real-legacy-dual-source-aggregate.json；8623-rowid-scale-verified.json；8649-heartbeat-transfer-DevStatus.md；8644-offline-performance-DevStatus.md。旧剖析中 SQLite executemany 包含 Python 生成器时间；报告自身约 0.728 s、累计 12.050 s，不可认作 12 s 纯 SQL。旧 rowid-v2 空间减少约 69.8% 是单一真实样本的空间结果，不是查询加速。

## 3. 当前 main 的 SQLite → History V2 查询 → JSON 全路径（本轮新测）

运行原产品 `GroundArchiveHistoryV2Service.query`，不是专写的查询代用品。独立构造四张合成表，各 2,500 行、仅主键，归档库 1,101,824 B，查询 24h/1m/四指标；不使用生产表或真实库。在单工作进程池内串行重启子进程，20 个独立进程各做一次首次查询和五次命中；另一进程采 profile 和 EXPLAIN。输入语义摘要 `4f8772e78e766e8a4a0d24004837a2da599882efad36d7f1d094900c8b8b0449`；源库前后 SHA 相等，始终无侧车。5,134 点、1,000 事件（产品上限）、18 个 null；排除 cache 命中字段后的全结果 SHA `0db965030f7f54ec8fca3fd2577abeba207998c27f7e686385056ca02c82b19b`。首次 canonical JSON 1,671,454 B，会命中时少一个字节。进程 RSS 高水位 107,752–108,000 KiB。

|范围|查询 P50/P95/P99 (ms)|查询+canonical JSON P50/P95/P99 (ms)|查询+JSON CPU P50/P95/P99 (ms)|按有计时请求换算吞吐|
|---|---|---|---|---:|
|新进程首次，n=20|82.55 / 99.53 / —|100.45 / 129.75 / —|100.44 / 129.73 / —|10.12 请求/s|
|进程内命中，n=100|24.29 / 111.82 / 135.20|38.55 / 128.20 / 151.51|37.16 / 128.20 / 151.51|19.30 请求/s|

串行单次预算，不含 Python 启动；首次页 ≠ 物理冷盘；命中 P95 波动大于首次 P50，分位不应拼接或相减处理。没有 HTTP、Electron、GPU、真实 UI 或并发采集。OS 记录 0 个输入块操作不等于代码不读库。分别 profile：首次 _query_cache_set 31.28 ms；_ping_points_for_metrics 27.08 ms；执行 SQL 14 次 13.05 ms、fetchall 4 次 8.51 ms；thin 4 次 1.26 ms。方法计时有嵌套，不能求和。EXPLAIN 显示合成库的 SCAN 及临时 B-tree，不代表生产索引缺失。优先验证大 DTO 复制、负载体积及按视口分段的正确性；旁路校验/减少必要点并非优化。当前 main 的 _thin 时间不足以支持优先迁 Rust。

## 4. 复现和正式门禁

将附带的 bench.py / history_bench.py 放在可写的独立审计目录。使用与产品依赖相同的 Python 3.13 环境。分别运行：
```sh
python bench.py /abs/path/to/pinned-main mesh
python bench.py /abs/path/to/pinned-main syslog
PYTHONDONTWRITEBYTECODE=1 NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 \
 NETCONSOLE_DATA_ROOT="$PWD/test-data/NetConsole/_runs/v2a-hot" PYTHONPATH="/abs/path/to/pinned-main/src" \
 python history_bench.py --processes 20 --warm 5
```
history_bench.py 的夹具取自冻结 8.6 的 8644 audit harness，仅测试根改至独立审计目录；通过 PYTHONPATH 实际导入本次 main 服务，标准库 SQLite 3.46.1。保存三个 JSON 文件，按进程记录原样本、资源和 EXPLAIN，产物不含真实业务数据。

**未测而必须在后续绑定硬件验收的指标：** 新主线的原始落盘/封段延迟、输入到持久化的峰值队列、每库锁等待及长期磁盘写放大、长稳 RSS/FPS、Windows Portable/安装态、实际主/备 AP 工况。首次可按“读盘及校验 → 解码/对象 → 核心计算 → 事务/索引/耐久 → 服务 DTO/请求体 → UI 绘制”逐段取证；记录每段输入/输出、CPU/墙钟/P50/P95/P99 与语义签名。两次以上可比复测后再批准生产更改。
