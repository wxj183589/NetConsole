# 08 性能瓶颈排序

以下为静态代码路径与已有历史证据结合后的排序。`Confidence` 表示对“存在该成本机制”的信心，不表示已测得的时间占比。

| 排名 | 瓶颈 | 机制 | 可能影响 | Confidence |
| --- | --- | --- | --- | --- |
| 1 | 活动 `devices.db` 初始化/兼容恢复 | `_current_site_name()` 在 `create_app()` 返回前初始化数据库；可能进入事务、DDL/backfill、integrity check、checkpoint | Backend health/handshake、Electron ready | 高 |
| 2 | Ground 构造与 AP Identity index | `build_ground_runtime()` 创建 Ground DB 和多个 site DB 对象；Supervisor 构造同步 `ensure_index` | `application_building`，并增加 SQLite 锁/I/O 竞争 | 高 |
| 3 | Quick Ping 全量 manifest 恢复 | 启动先取 SQLite 500 条，再递归读取全部 `*/runs/*.json`，排序并可能回写 | 历史 run 越多，启动文件 I/O 越大 | 高 |
| 4 | Ground 首次 heartbeat recovery/投影 | 线程中按 segment checkpoint 检查并回放未提交后缀；高优先级策略可能靠近 ready | 首次运行 CPU/磁盘尾延迟 | 中高 |
| 5 | MESH catalog backfill | 首次 summary/list 触发 profile、aggregate、source detail 枚举和 stats | 首屏邻近 I/O、后台竞争；TEST 可能同步阻塞 | 高 |
| 6 | Online MR session list | 所有目录 metadata 读取、Python 排序、再 slice | session 数增长后首屏列表线性增长 | 高 |
| 7 | 多级 raw/parsed/derived 读取竞争 | 同源数据被多种查询或 backfill 同时打开 | HDD/冷缓存场景下尾延迟和锁等待 | 中 |

## 第一名：Database.initialize

证据链：`create_app()` 在 activity site resolve 后才可完成；`_initialize_active_site_database()` 调用 `Database.initialize()`；`Database.initialize()` 包含 WAL、事务、schema compatibility、backfill、integrity check 和 checkpoint 分支。这个链路尚未被 startup profiler 分解，因此目前不能说某个具体 backfill 是最大项，但它是最靠近 ready 的同步大桶。

## 第二/三名：Ground + Quick Ping

Ground 的 Repository 初始化包含 schema/index 维护；Supervisor 构造立即做 AP identity index。Quick Ping 构造还同步清理 stale `.part` 和恢复历史 manifest。二者都具有“数据量越大，启动前扫描越多”的增长曲线，且与当前业务功能开关相关。

## 第五/六名：首查询而非 Backend 启动

MESH 和 Online MR 的风险更准确地称为 first-page/first-query bottleneck：不一定延迟 Backend health，但会影响用户从 ready 到有效页面的时间。启动总时间和首屏交互时间必须分开报告，否则会把不同问题混成一个“启动慢”。

## 不应误判的项目

- Ground SQL synthetic 的毫秒级 P95 不能证明真实大库启动也很快；它只说明特定批量查询在 synthetic fixture 上可接受。
- 800 IP 汇总尾延迟不能直接外推为启动瓶颈；它包含高负载、锁等待和运行期写入。
- MESH 历史文件数量或 parsed DB 字节不能替代首屏 API/SQL/render 分段数据。

## 归因所需最小证据

对每轮记录：`backend.application_building` 总时长、active DB initialize 子阶段、Ground repo init、AP identity index rows/time、Quick Ping manifest count/bytes/time、MESH backfill files/bytes/time、Online MR metadata count/time、SQL count/ms、文件读取 bytes、SQLite lock wait、Renderer navigation/DOM/mounted/interactive。缺少任一关键项时，归因保持 `NOT VERIFIED`。

