# V2-C05 Resident Heartbeat：产品原生 fping 输出持久化

现有 `GroundUnattendedSupervisor` 可显式注入 `heartbeat_v2_output`，真实的 `HeartbeatSupervisor._tick` 执行原有库存同步、驻留 Heartbeat 配置与目标规划，再由 `FleetPingSupervisor` 的分片工作线程把 V2 持久化回调传入现有原生 fping runner。没有更改 fping runner、默认后端组装、默认采集模式或已有 Windows 工具初始化。未注入时保持旧路径。

隔离装配可显式选择 **STANDARD** 或 **COLLECT_ONLY**（默认不注入，继续使用旧版行为）。驻留采集入口拒绝 OFFLINE_REPLAY；没有通过这个入口启动离线回放。显式指定已采纳的局点 UUID 和旧局点键，检查产品数据库和运行目录位于隔离 TEST DataRoot，同时将 FILE/回执写到独立的、拥有者私有的 `v2-capture`。当前证据层只在 POSIX TEST 开启；每个注入实例最多保留 64 个流、4,096 条已接收记录、16 MiB 字节负载（另有回执和文件系统开销）；超过上限或未获得持久化回执，报告捕获失败，不解析该记录。此测试预算不是长期生产保留策略。

每个原生分片进程有独立 Generation；同一次启用 Period 内共享 Session。分片启动前固定 MR/主地址/备地址目标清单，摘要确定 Source，不从未解析的日志猜测。连续两次收到相同的诊断行不按内容合并。输出是 fping 的合并 stdout/stderr 记录，不是 ICMP/以太网线上字节。每条未解析记录的角色为 UNKNOWN：一个分片可混有不同目标样本和诊断。产品解析后仍按既有 IP 路径分离 PRIMARY/BACKUP；同 IP 的跨设备或主备角色冲突不会强行归属，新主备身份取代旧配置时启动新分片并挡掉旧身份迟到的业务样本。没有将混合分片的整条输出伪标为特定设备，不声称同时完成按地址重新封段/统一 Catalog。

模拟原生进程入口覆盖：真实 Heartbeat 调度、同一分片主备样本各自计入业务摘要、CRLF/非法 UTF-8 诊断精确保留、解析前读取已持久化回执、写入失败同时取消仍报告失败、关闭并重启后分别读回两代回执。未执行任何实际 fping 子进程，未连接现场设备或改写正式数据库。


## COLLECT_ONLY 的真实调度路径

`HeartbeatV2Output(mode=CollectionMode.COLLECT_ONLY)` 交给原有 supervisor 与 fping 分片 worker。仅保留库存同步、目标和主备身份、并发分片、子进程启停、原始证据和运行健康。真正的原生 fping runner 使用 `parse_output=False`；不执行旧版归档恢复、fping 样本解析、状态转移、样本回调、RTT/丢包计算、旧 NDJSON/压缩写入、定位关联或 Snapshot 投影。没有凭原始字节推定连通性或采样成功。

优雅停止后，确认的有序回执范围重新校验并封段；这不是对尚未被应用读取的传输数据的完整性声明。非预期 EOF、写入或封段失败保留已确认的前缀，不发布完整封段，报告运行错误和未封段数量。退出资源已全部回收与回执已成功封段分别记录。只在阻断网络的模拟子进程+原生 runner 路径验收，未验证机器突然掉电、真实 fping 或 Windows。
