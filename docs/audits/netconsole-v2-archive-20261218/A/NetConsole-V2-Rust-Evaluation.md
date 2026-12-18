# NetConsole V2-A｜八个 Rust 候选的取舍

**结论：不整体迁移。** 以 GitHub main `997037d270301037cef49354e115b9f97dfe5dd4` 为产品基线。Git 跟踪目录中无 Cargo.toml、Cargo.lock 或 .rs。8.6 分支上的 PyO3 crate `783c396329d411d2dcca32180107656573f8f014` 是可复用实验资产，并非 main 的默认能力。一个指标内核有同输入 A/B，另外七类没有支持 Rust 迁移的端到端 A/B。未构建 Windows wheel、未打包，未迁正式库。

## 八项决策

|候选|产品锚点 / 当前实现及限制|优先试验与收益判断|放行标准、回退|
|---|---|---|---|
|1 大规模历史转换|services/mesh_import_service.py:55；parsers/mesh_log_parser.py:130 逐行读取后仍构建结果和诊断列表。8.6 双源历史归档另有完整重建证据，不是此入口。|先测解压/解码/对象/映射/SQLite 的 CPU、字节和 RSS，比较有界批次和两次解析的可替代设计；严禁取消完整校验。Rust 收益未知。|字节/行号/故障诊断和拒绝损坏必须与旧路径相等，异常中断仍无半成品。保留 Python 全量对照。|
|2 高频 Syslog|services/ground_unattended/syslog_runtime.py:585 原始写入、:728 durable checkpoint、:1071 WMESH 业务解析。|本轮 256 条内存解析 P95 1.567 ms；应先证实真实落地/排队/索引或 CPU 何者超标。不同于旧归档 TCP 包载荷重放。当前不迁。|同原字节、正确拒绝/未识别、接收时间与设备时间不混；Python 回退，比较接收至耐久落地 P95（非单次 parse）。|
|3 MESH 历史数值|parsers/mesh_log_parser.py:227、:455、:484、:555；在线 MR 亦有调用（core/mr_collect/parser/online_mr_parser.py:121）。|8.6 cp313 Linux 仅 4 项时长和 14 对指标做 Rust；后续复核同一组热 P95 优化 Python 4.30/Rust 3.82 ms，P99 4.64/4.71 ms，收益不稳定。main 本轮 Python 256 输入 SHA 与旧 A/B 相同。|可保留 opt-in，异常 token、溢出、中文/空字段、零值和返回结构对照。Windows x64 wheel + Python fallback + PyInstaller 需独立验证；不因微基准启用默认。|
|4 History V2 时间序列|services/ground_unattended/history_v2_archive.py:172 查询、:404 聚合、:560 抽稀。SQL GROUP BY 后 fetchall → Python 对象/抽点 → 缓存/复制。|先量 EXPLAIN、结果基数、查询、DTO、序列化、实际画面与取消分布。仅当下采样 CPU 自身是瓶颈再评估 Rust；不把整库 SHA 当 SQL。|保留首末点、峰值、加权平均、null/GAP、来源引用；命中/首次分开；Python 抽稀回退。|
|5 归档压缩|services/ground_unattended/syslog_runtime.py:151 RawCompressionWorker、:387 压缩、:569 完整性；raw_lifecycle.py:170 恢复。|原 codec 本已由本地库执行，Rust 并非自动更快。先量流式块、队列、压缩级别、盘吞吐，以及原始落地优先级。|比较同压缩算法/等级及等价体积，核对解压 SHA/峰值 RSS/停机恢复，不凭 gzip 后体积占比宣称全站节省。保留旧 reader/writer。|
|6 数据库批量迁移|services/lightweight_site_database.py:432 核验、:489 附加只读源后按表 INSERT…SELECT、检查外键与业务引用。|先测事务长度、索引维护、临时表、VACUUM 与 fsync 分项。8.6 rowid 空间实验不等于生产加速；不把 SQL 移进 Rust 就算优化。|只在副本，检查同一站点/身份/历史、重复导入、关联读回与回滚。保留旧格式只读和当前 Python 编排。|
|7 H3C CLI 文本|parsers/h3c/transceiver_parser.py:11/42/67、parsers/h3c/ac 下的 FIT-AP / AP 地址/无线解析器。|优先复用采集证据、合并重复命令、按样本区分型号/编码；先剥离登录、网络等待及数据库。没有当前 CPU 支配证据。|合法、截断、缺字段、UTF-8/GB18030、光功率 N/A 均保留来源；不合并 AP 端/交换机端。保留 vendor-specific Python 解析器。|
|8 MR / Heartbeat 批量|core/mr_collect/parser/online_mr_parser.py:304；services/ground_unattended/heartbeat_state.py:239/712 分 IP 状态及列车聚合。|分开计量纯字节处理、每目标状态更新及 SQL 持久化。8.6 真实 Heartbeat 74,347 行历史结构化记录的传输不构成该状态机或 Rust 的实测。|主备独立、重试/乱序、声明缺口不等于掉包；不得把旧 NDJSON 伪称新原始帧。按 schema/型号回退 Python。|

以上相对路径除非另注，均以 `src/netconsole/` 开始。若进入后续 V2-D，再在 Linux 及 Windows 原生机器使用相同输入、完整业务摘要、同一并发与持久化门禁，覆盖 P50/P95/P99、吞吐、CPU、RSS、输入输出字节。低配端边采边压、磁盘舞动及 GUI 并发与单核解析不是一个负载。无证据时不填写预计倍数；100×是项目目标，不是任何候选的承诺。
