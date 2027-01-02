# 地面无人值守服务

## 用途

本目录实现轨道交通地面无人值守的应用编排与后台生命周期，包括运行时间窗、基础资料库存、独立心跳/快速 Ping、AC/Syslog 状态、深度采集调度、时间轴和每日归档。

## 边界

- FastAPI Router 只调用 `GroundUnattendedApplicationService`，不直接读取局点配置、SQLite 或运行目录。
- Supervisor 独立于 Vue 页面生命周期，由 FastAPI lifespan 启停；页面隐藏或关闭不停止后台任务。
- AC、Online MR、fping 和轨道交通基础资料复用现有 Service/Repository，不在本目录复制第二套设备采集实现。
- 所有局点数据通过 `PathResolver` 和 `GroundUnattendedRepository` 隔离；原始 Syslog/Ping 文件不写入长期主 SQLite。

## 主要入口

- `application_service.py`：API 用例边界、DTO 映射和当前局点约束。
- `heartbeat_supervisor.py`：Backend lifespan 持有的常驻心跳 owner；库存热更新、独立配置、
  稳定 resident 流、快照/丢包恢复、批量持久化和错误隔离；Ground 不控制其启停。
- `supervisor.py`：时间窗状态机、恢复、常驻 AC Poller 编排、调度和停止归档。
- `../ac/mesh_link_resident_polling_service.py`：每个 run/controller 唯一的 resident Task、受控控制/状态
  文件、单 Worker SSH 复用、间隔热更新、立即轮询、同 Task 重连和正常停止。
- `boot_config.py`、`syslog_runtime.py`：Information Center 只读核验、受控修复与 WMESH UDP 接收；
  Receiver、raw writer 和 parser 分线程运行，内存队列溢出进入当前 run 的受管 `_spool`。正常停止等待
  raw、metadata 和投影收口；异常恢复按 at-least-once 重放保留 spool，不宣称 exactly-once。
- `position_engine.py`：按 MR 的有效事件时间和接收序号归并 Syslog 位置；重复与旧事件幂等处理，
  精确 AP 身份、当前/上一个 AP、事件历史和阶段时间写入同一位置投影事务。
- `fleet_ping.py`、`heartbeat_state.py`：基础资料驱动的持续分片心跳、双 IP 任一成功聚合、单 MR 10 秒与双端交集 120 秒状态机、持久化及重启空窗保护。
- `quick_ping.py`：独立 run、默认无限时长的人工诊断；有界 worker/缓存、逐 MR 分段、后台校验压缩、历史查询及终态保留策略。
- `timeline.py`、`history_query.py`、`history_export.py`：统一事件时间轴、九类历史索引和独立 Export Process 全量筛选 CSV。
- `identity.py`：将历史列车/MR 别名、端位和管理 IP 解析为稳定 Ping 查询身份；`run_id + target_ip`
  唯一时不再被漂移的 MR UUID 排除，冲突和参数不一致返回稳定错误。
- `raw_query.py`：按运行/列车/MR/端位/时间预筛，流式查询 active 或 READY ZIP 中的 Ping/Syslog
  NDJSON；Syslog 无记录级筛选的首屏按最新文件优先读取，旧 WMESH 只对返回页或确实依赖解析字段的
  有界筛选执行 read-time parse。交互查询限制为 128 个文件、250,000 条、128MB 和 8 秒；单一
  ACTIVE/ARCHIVE 不建立全局去重集合，MIXED 使用 250,000 个稳定键的上限。
- `raw_deletion.py`、`raw_lifecycle.py`：删除预览/确认、Job Center 投递、文件生命周期锁、同目录
  `.part` 原子重写、Registry revision、派生 provenance 和删除审计；只允许已完成 run 的
  `CLOSED/RECOVERED/PENDING` Syslog，READY ZIP 永久不可变；已登记 gzip 的文件也拒绝记录级改写，避免双副本不一致。
- `archive_reader.py`：READY ZIP 的受管路径、大小、SHA-256、manifest、成员哈希、CRC、路径和压缩预算
  校验；普通原始列表只做路径、READY、登记大小、ZIP/manifest/成员边界检查，并在读取目标成员时校验
  CRC，完整 ZIP 与成员 SHA-256 保留给详情和显式重新校验。只读流式访问登记成员，不解压或重写归档。
- `ap_resolver.py`：作为 `ApIdentityQueryService` 的薄适配器，按页/批次解析 distinct Peer、
  Radio/BSSID，缓存以 Identity revision 为失效边界；物理 AP MAC 不作为 Peer 证据，歧义保持未绑定，
  不读取或写入 AP Identity 内部表，也不维护第二套 Alias 索引。
- `deep_scheduler.py`：每日覆盖队列、置顶和并发预算；按 CT/CW 管理 IP 构造强制 Online MR
  `FpingConfig`，由共享 `FpingV5ProbeRunner` 进入运行态后才继续 SSH 深采。
- `archive_service.py`：manifest、ZIP 校验、原子发布和保留清理。

Profile 的 `deep_collection_master_enabled=false` 表示轻量监测模式：Ground 继续 AC、
Syslog 和位置关联；Heartbeat 始终按独立配置运行。Deep Scheduler 只同步/收尾已有任务，不再填充新槽位。每个 Ping 目标的激活时间
持久化；默认前 10 秒仅写原始样本，不进入有效统计。

普通停止和停止并归档使用 `ground_unattended_operations` 持久化操作状态。Supervisor 停止新的深度
调度后先进入 `STOPPING_AC_POLLER`，请求每台 resident Worker 完成当前命令、关闭 SSH 并正常退出；
之后再核对深采、UDP 线程、监听端口可重新绑定、接收队列和 OPEN 文件。AC Poller 超时
记录 controller/task/连接状态并有界强停，不伪装完成；归档通过回调更新准备、写入、校验、登记和清理
阶段。暂停深度调度不会停止 AC Poller 或 Syslog；任何 Run 终止均不停止常驻心跳。
Backend 关闭另行停止 Heartbeat 分片并保存缓冲；停用独立心跳配置保留历史。

`/status` 不回退最近一次已完成运行；活动运行、最近运行、活动操作和最近终态操作独立映射。页面统一
使用 `selectedRunId` 查看 Run 的 Ping、Syslog、时间轴和深度采集；心跳页查询 resident 流。当前运行默认最近 30 分钟，历史运行默认
实际起止时间；active 文件已清理时可从 READY ZIP 读取，混合来源按稳定记录标识去重。Syslog API
只投影公开 DTO 字段，不下发 `raw_bytes_base64`、内部局点或设备数据库标识；每次请求记录
`GROUND_SYSLOG_QUERY_STARTED/COMPLETED/FAILED` 并通过响应头或错误详情返回 `request_id`。

## 数据安全

运行数据位于业务根的 `sites/<site_id>/files/rail_transit/ground_unattended/`，路径由 `PathResolver` 解析。归档校验失败时保留 active 原始数据；删除归档必须经过当前局点校验、显式确认和 Repository 状态检查。运行历史删除只移除历史 run 索引及其关联查询数据，不会自动删除历史归档 ZIP；记录级 Syslog 删除只能使用 opaque file/sequence/line 身份，Vue 与 Router 不接触物理路径、文件 API 或 SQL；锁、revision、文件哈希和 SQLite 派生清理由生命周期服务与 Repository 协作完成。自动测试只能使用 `RuntimeMode.TEST` 与 `<repository-parent>\test-data\NetConsole\<run-id>`。

R2.3 位置语义：Event Time 不可信时使用 Receive Time 并标记时间精度受限；位置状态不因未识别 AP、
不完整事件或解析失败而清空，AC 延迟快照不能覆盖较新的 Syslog 位置。Raw Writer、Parser 和位置
批处理均为有界队列；健康接口必须能观测队列长度、最老等待时间、EPS、重复/乱序以及阶段延迟。

## 验证

优先运行 `tests/test_ground_unattended_*.py`、API/命令守卫定向测试，以及 Ruff、架构 Guard、Web 类型检查和生产构建。真实设备验证默认只读；任何配置写入都必须通过固定命令白名单和审计记录。

## 相关文档

- [地面无人值守 V2](../../../../docs/rail-transit/ground-unattended/README.md)
- [数据布局](../../../../docs/storage/DATA_LAYOUT.md)
- [Online MR](../../../../docs/rail-transit/online-mr/README.md)
- [项目架构](../../../../docs/ARCHITECTURE.md)

### V2-C 执行模式（产品入口，隔离验证）
既有标准工作区和无正文的 `POST /start` 沿用原主管调度；不默认启用 V2。
从标题栏“执行模式”进入轻量任务控件，该控件不会挂载标准工作区或其高频图表。
`GET /execution-modes` 返回后端绑定局点和各端口实际可用状态；非标准
`POST /start` 发送 `{mode, expected_site_id}`。错站、未知模式、未接线和未隔离时
拒绝执行，不自动回退。COLLECT_ONLY 只调用原始采集端口；OFFLINE_REPLAY 只调用离线端口。
只有显式 TEST、测试数据根、禁止生产写入、启动即禁用旧采集的进程才可绑定非标准任务。
能力表不是设备验收；不得将 `available=false` 的来源视为已迁移，也不表示整个产品已可使用该模式。

模式任务控制与常驻 Supervisor 状态互相独立。后端只有安装了相应管理端口才公布
`can_status` / `can_stop`；界面仅用启动回执返回的 `v2run_…` 查询。
`GET /execution-runs/{run_id}?mode=…&expected_site_id=…` 查询同一任务，
`POST /execution-runs/{run_id}/stop` 请求协作式停止，正文包含同一模式和局点。
停止请求不等于已停止，直到后端回报终态；已终态任务不再触发控制。失效、错站、错模式
不会改用旧 `/stop`，也不会从旧界面的运行提示推断 V2 状态。尚无实测计数时返回空值，
面板不显示推算值。这里不是全局任务历史，重新打开面板不会自动找回上一次会话的任务。

隔离资源快照的能力由 `GET /execution-modes` 的 `can_resources` 公布，默认不可用。
`GET /execution-resources?expected_site_id=…` 只读取当前绑定测试局点，不接受目录或设备参数，
同一时间只允许一个采样。界面进入时读取一次，其后手动刷新，切站时丢弃在途结果。
CPU 为宿主利用率、RSS 为当前后端进程驻留内存；原始写入速率与延迟来自获确认的持久化观测，
不等价于磁盘基准。采样缺项保留为空，实测为零才显示零。压力结果仅代表该次采样的调度判断。

在显式隔离 TEST 的 resident Heartbeat COLLECT_ONLY 下，关闭调度器与停止探测分片共用调用方
的等待预算。超过预算仍有活跃分片时报告 `HEARTBEAT_DRAIN_PENDING`，允许再次排空，
不把在途响应标为丢失。收到完整停止但原始分段未获持久化确认时报告
`HEARTBEAT_RAW_INCOMPLETE`；当前 owner 不再因退避过期、名单轮换或配置变化启动新分片，
也不把停用显示为干净完成。此前逐条确认的原始字节保留；未封段不等于可恢复或可交付。
该保护不改变传统和 STANDARD 模式。
