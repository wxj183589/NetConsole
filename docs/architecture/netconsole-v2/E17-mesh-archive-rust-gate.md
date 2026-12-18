# E17｜MESH ZIP 到历史页：Rust 端到端引入门槛

**决定：当前 V2 继续使用原装 Python。** 未引入 Rust 源码、扩展、开关、数据库变更、生产打包或运行时依赖。只在隔离 Linux TEST 进程中借用已归档的单行数字核。不能用一次 kernel 测量推断低配 Windows、现场延迟、整体 100× 或代码减半进度。

## 产品路径与三个对照臂

Electron/Vue 的 MESH 导入、分页、历史曲线与事件所用路径：
`POST /api/rail-transit/mesh-analysis/bundles/preview` → `POST .../bundles/import` →
注册 `mesh_bundle_import` → 正式 `MeshBundleImportService` 复验、暂存及发布 → `MeshImportService`/本文测试的旧格式 `MeshLogParser` →
正式索引和详情 SQLite → `/summary`、`/profiles`、`/sessions`、详情、分页、主动路径、RSSI、事件、时间线、原始来源等实际 ASGI 读取。
HTTP 202 使用测试进程适配器把已登记的同一 Job 参数交给真实注册 Worker，实际启动器/子进程和 Electron 不属于此测试；任务业务、SQLite、校验与 DTO 路径都是真实实现。

| 臂 | 路径 |
|---|---|
| A V2 | `bca4e94409004e68c7a7d91db6d5794005a54072` 原装 Python |
| B 冻结纯 Python | 仅在本次测试进程换入 `b8ae8de960804b4803470a5e04c9ada31eda036c` 的同一个旧日志记录方法，关掉冻结版可选 hook；V2 Worker 及 DB/HTTP 不变 |
| C 冻结 Rust 核 | B 的同方法 + 已归档的 `_netconsole_mesh_fast.so`，同 CPython 3.13、ABI 1 和严格整行回退；没有将归档的产品或压缩/SQL 替换成 Rust |

核对冻结 parser SHA-256 `058d6cd458298b6c245db88031ddd9061a6b79823a52e6c6ee20db986b885048`，Linux x86_64 ELF SHA-256 `a53eca222fb806ed7a197053a5b86dd4b819259234140ca351d329ac6611b92b`。受管 CPython 3.13.5 成功实际加载 ABI 1；已存二进制在本次测试前已存在，不装轮或重建工具链。旧 parser 与 V2 的相关差异仅 loader/ABI 和该数字分支，先做 A/B 完整比对，再比较 B/C。这里不是 H3C AC MESH V9 解析器，也不是其他归档来源。

## 整体正确性和物理观察

一份确定性 ZIP 含 CT/CW 两份日志，分别用 UTF-8 明文与 GB18030 gzip；每侧 2,500 个合成采样块。覆盖主/备链路、LinkCnt=0 筛除、同一快照多行、重复同时间、数字回退、空/越尾页、诊断及整条链原始与解析关联。共 5,366 条实际导入链路记录、186 项诊断、2 个明细库新来源，两个原始入档成员的 SHA-256 与各自输入一一一致。

三臂相同 ZIP SHA-256 `cffb5749eb0f8dbb526a2f293b3336bcb93f528b79d49d5b0d370a281213ea72`，
21 次读取和 HTTP 预览、202 确认、Worker 完整收据及原始字节证据一致：`9185bfc267c64a44b7c2001896afcb5dcd904d3816fb502274745abb17411a7b`。
固定测试 ID、产品时间、提取成员 mtime 与响应中的自计时字段；外部真实计时不固定。没有从 HTTP/Worker 比对删除字段。完整业务比较 SHA-256：`6aad6a51d67a9be9ee2a5306b01b9c5dffc700f1dc98c1ee132de5087be3e23e`。

完整 SQLite 模式、列和记录也逐表验证。每臂保留两个原生物理观测及逐表原摘要：`source_files.parsed_db_size` 是当时文件布局观测（并非链路事实），`mesh_session_index.source_revision` 本来就散列绝对路径与 detail 文件 mtime/size，已在每臂用实际 SQLite 来源与文件独立重新计算。其余所有 SQLite 字段参与业务对照。完整物理收据随临时路径或时点而异，不声称数据库文件逐字节相同；输入/归档原始日志字节则是严格 SHA 一致。

## 无探针端到端测量

Debian 13 x86_64、CPython 3.13.5、SQLite 3.46.1、AMD EPYC 9V45，CPU affinity 0–8，合成 TEST 文件落在共享云端 ext4。每臂四个独立进程。四轮顺序 A/B/C、B/C/A、C/A/B、A/C/B；分段探针附近 1 分钟系统负载 1.41–1.89，无探针阶段未逐次抓后台负载。所有样本均保留，不因方向变化删点。样本范围不能当 P95/P99。

| P50（4 样本/臂） | A 原装 V2 | B 冻结纯 Python | C 冻结 Rust |
|---|---:|---:|---:|
| 端到端墙钟 ms | 4,709.961 | 4,422.962 | 4,435.110 |
| 端到端进程 CPU ms | 4,513.557 | 4,212.068 | 4,158.836 |
| 注册 Worker 墙钟 ms | 2,616.988 | 2,451.757 | 2,413.780 |
| 21 次产品 HTTP 读取墙钟 ms | 1,270.619 | 1,208.281 | 1,258.247 |
| 进程峰值 RSS KiB（含固定启动） | 297,542 | 299,670 | 300,264 |
| Linux 逻辑读字符 B | 217,837,518 | 217,886,670 | 217,837,520.5 |
| Linux 逻辑写字符 B | 72,683,688 | 72,728,761 | 72,683,739.5 |
| Linux 内核 write_bytes B | 75,718,656 | 75,735,040 | 75,857,920 |

B/C 各轮端到端墙钟 ms：4,387/4,445、4,896/4,483、4,459/4,425、4,038/3,890。B→C 的 P50 墙钟慢 0.27%、CPU 低 1.26%、进程峰值 RSS 高约 594 KiB；没有稳定可用的端到端收益。A/B 没有 Rust，A→C 差值不归因于 Rust。内核 read_bytes 仅见 0 或 4 KiB，所以不是冷盘；逻辑字符覆盖整个阶段、不是实际设备读写。每轮最终产品读取约 3.26 MB JSON，SQLite 文件实际大小和处理时临时写入不同。

## 分段归因：单次单独探针，不作端到端性能样本

| 热路探针 CPU 毫秒 | B 纯 Python | C Rust |
|---|---:|---:|
| ZIP/成员验证（3 次，排除观测到的子阶段） | 168.7 | 157.7 |
| 提取复制（2 次） | 1.5 | 1.1 |
| 正式 parser 读取/解压与偏移（排除解码/GC） | 26.8 | 24.6 |
| 文本解码（含在验证、hash 扫描与 parser 内，排除 GC） | 96.1 | 91.7 |
| Python 数字时长 + 14 对指标（排除 GC） | 67.4 | 1.6 |
| Rust 调用含 ABI 检查与 Python 组装 | 不适用 | 28.1（内含原生调用约 4.7） |
| SQLite 写入流水线本身（排除已单列派生/GC；含 Python 绑定与转换） | 259.6 | 189.7 |
| SQLite 派生分析（6 次，排除 GC；含 Python/SQL） | 577.9 | 549.0 |
| AP 身份投影（排除已观察子阶段） | 351.1 | 352.1 |
| 真实主链路图 / Links / 切换事件查询与 DTO 本身 | 286.4 / 164.3 / 75.0 | 272.9 / 147.7 / 55.8 |
| 23 次 HTTP 响应校验及 fastapi 序列化阶段 | 11.4 | 13.9 |
| 独立 Python GC（归属会随分配时点变化） | 765.8 | 792.2 |

各阶段的 CPU 测量用线程计时，存在不同阶段/请求的装载及其他未标记成本，不能把包络与子阶段相加。B 的数字路径约占该次带探针全链 CPU 的 1.4%，不应由纯核速度外推端到端收益。C 在两次产品 Worker 文件解析中尝试 5,504 次数字 helper，5,408 次通过 ABI 并使用其返回数据，96 次按旧 Python 整行回退。预览、确认、SQLite 和 HTTP 回读不调用该核；5,504 是方法调用而不是独立业务记录数。下一步优先剖析 SQLite 派生/投影、AP 映射和真实查询/DTO 物化，不扩大 Rust 覆盖。

## 八项 Rust 候选：继续保留，不扩大生产迁移

| 候选 | 现有证据与下一道门槛 |
|---|---|
| 大规模历史转换 | V2 已能做离线重建验证（D14/D15）；未拆出足以覆盖 FFI/复制的纯批量转换核。先用同输入区分读取、解码、投影与 SQLite，再比较乱序、多身份及全字段。 |
| Syslog 高频解析 | E06 每轮 128 条，实际接收落盘 1,024 次 fsync 的墙时明显；D22/D23 已改善回压与队列边界。先记录解析、同步落盘与队列各自占比；Rust 不能减少校验或原始回执。 |
| MESH 历史 | 本次三臂实测确有同 ABI 数字核命中，完整导入/读取未证稳定生产收益。先查 SQLite 物化、派生分析与大 JSON；单行过 FFI 的结构没有默认采用依据。 |
| History V2 时间序列 | E14 在相同 SQL 下 24h 中间 Ping 点完整字典 5,768→169；E02 已测真实产品历史 HTTP，需进一步分离 SQLite、DTO 和渲染后只选可证明的计算核，不删 0/unknown/GAP。 |
| 历史压缩与归档 | E07 删除一次确定可省的读取，通过独立验包；未证明压缩算力压过磁盘、哈希、复制及保留规则。先比较相同字节与压缩比，保留可恢复发布。 |
| 数据库批量迁移 | B09/B13 只读源和影子库、索引及 journal 实验具证据。先测行转换与批事务、写放大；不迁移正式数据库，不用 Rust 改变原子性。 |
| H3C CLI 解析 | D16/D18 涉及采集与回显持久化，E16 真实注册任务能复现 SQLite 等待，不能由此认定 CLI parser 是热点。先测断网离线大批 V5/V7/V9、GB18030 及字段错误行为。 |
| MR/Heartbeat 批量计算 | E10 在现产品实际链路减少页外 loss 读取；E11 的 Task 连接复用是未启用候选，Windows 文件替换风险未关闭。先测双身份/乱序/恢复大批回放，未确定值得做纯计算核。 |

## 复现

在 Linux TEST 用既有 v8.6 源码归档与该二进制产物；无二者也可单跑 A。使用预先存在且专用于合成测试的 ext4 临时目录作为 `TMPDIR` 才能重现本次 I/O 口径。脚本始终自行创建并释放隔离 DataRoot，拒绝非 TEST、允许正式写入或不禁用采集的环境；不使用任何现场数据或设备。

```sh
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 NETCONSOLE_COLLECTION_MODE=disabled
export PYTHONPATH="$PWD/src:$PWD" TZ=UTC
git -C "$FROZEN_86_REPO" show b8ae8de960804b4803470a5e04c9ada31eda036c:src/netconsole/parsers/mesh_log_parser.py > "$TMPDIR/e17-frozen-parser.py"
for arm in current archive-python archive-rust; do
  python scripts/dev/benchmark_v2e_mesh_archive_rust.py --snapshots 2500 --arm "$arm" \
    --archived-parser "$TMPDIR/e17-frozen-parser.py" --native-extension "$FROZEN_86_NATIVE_SO"
done
```

每臂须独立进程，跨轮互换顺序；额外单次加 `--profile` 输出分段和 native 次数，不混入性能样本。对比 `input_sha256`、`all_http_and_worker_fields_sha256` 与 `complete_business_receipt_sha256`，并保留物理 `complete_receipt_sha256`、阶段、RSS、I/O 与各样本。需要全量临时合成 DTO 时显式加 `--dump-receipt`，不提交临时原始样本。

验证：15 轮实际产品链（12 次无探针 + 3 次分段）；104 项 Python 通过，1 项旧最近链路 HTTP 用例在入口前因 Linux x86_64 无其默认平台工具而失败；本次没有产品文件变更。实际 benchmark 路由使用隔离 TEST 无网络服务。Vue/API 82 项通过，架构门禁 12/12，Ruff 通过。
