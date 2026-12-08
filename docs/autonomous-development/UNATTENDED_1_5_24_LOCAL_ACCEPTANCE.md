# 无人值守本机回归与性能记录

2026-12-08 在 Windows 开发机运行，源码基线为 6acfefb6。专项状态 PARTIAL。本机 UDP 收发、原始日志落盘、解析、位置投影、停止排空、接收器重启及跨进程读取通过。HCL 在线采集和安装态无人值守尚待验收。

## UDP 突发负载

通过 scripts.dev.syslog_loopback_profile_20261116 在 127.0.0.1 上发送合成 H3C MESH 报文。每台 MR 发送一对相同报文。下表每行的发送数、原始记录数、解析数和事件行数均相等，三轮丢弃数均为零。延迟为接收器的位置延迟指标，吞吐以整批发送至排空的时间计算。

| MR 数 | 每项记录数 | 队列峰值 | 位置延迟 P50/P95/P99（ms） | 吞吐（条/s） | 跟踪到的 SQL 语句数 |
| --- | --- | --- | --- | --- | --- |
| 20 | 40 | 39 | 785 / 787 / 787 | 48.417 | 1272 |
| 50 | 100 | 98 | 745 / 748 / 749 | 129.347 | 2402 |
| 100 | 200 | 195 | 776 / 781 / 781 | 242.430 | 4332 |

SQL 统计覆盖整个仓储调用窗口，包含建连、查询、批处理和事务控制语句。各负载对应的三份 SQLite 均通过 integrity_check，foreign_key_check 返回零行。该轮与三链路模拟同时运行，指标仅描述本次突发负载。

## 三链路及恢复

scripts.dev.ground_unattended_r2_3_1_simulation 使用合成 AC 全量和增量数据、Heartbeat 探针模拟、真实 Syslog UDP 套接字和独立 SQLite。首轮接收、写原始记录、解析、db_saved 各 402 条，丢弃和解析错误均为零。最终 100 台 MR 均关联预期 AP-B。200 次位置更新延迟 P50/P95/P99 为 2969 / 3854 / 4011 ms。重启 Syslog 接收器后新报文将目标 MR 更新为 AP-C，原始记录总数升至 403。两次关闭均排空并释放端口。

Heartbeat 管理 200 个目标、17 个模拟探针分片。停止时 17 个分片全部退出并持久化元数据。AC 对账写入 301 行 delta，延迟快照对 100 项返回 SYSLOG_NEWER，后续快照使 100 项恢复 CONSISTENT。该轮索引库和探针事实库 integrity_check 均为 ok，foreign_key_check 均返回零行。

## 消费者及未验证范围

六项定向 pytest 通过，涉及压缩原始文件的 API 回放及归档读取、Backend lifespan 重启 Heartbeat、API 读取恢复状态、两个独立客户端进程向同一个 Core 查询 AP 上下文、并发请求合并及失败后缓存恢复。跨进程用例通过 HTTP 轮询，主动推送到 Renderer 的延迟尚未测量。

本机进程清单未见 HCL 或 VirtualBox。现有实验报告记录过 WX5540H-HCL、S6850、WA6320-HCL，本次查阅的报告没有可直接核实的管理端点。本次真实 HCL 上下线、改名、AC 主备切换、真实 fping、长稳运行及安装态进程异常恢复均为 NOT VERIFIED。

## 证据

证据位于 Workspace 的 test-data/NetConsole 下，供本次集成交接复核。

| 相对位置 | SHA-256 或用途 |
| --- | --- |
| rail124-udp-20261208-a/metrics.json | 8862F021D24D2A9715E293E1ACAD2DA16E404F59D5804C7F080B99EE06367AF0 |
| rail124-three-chain-20261208-a.json | 9994713F521E90ADE0543CA2672F8C8E1A079B87046D816AE913B2850E3F8738 |
| r2_3_1-sim-20261208-161008-38fdce04 | 三链路原始文件和独立 SQLite |

PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0

## 2026-12-08 模拟器启动后的设备复测

WX5540H-HCL 通过产品 AC 采集流程执行 11 条命令，返回 SUCCESS_WITH_ROWS，解析出 2 台 FIT-AP。交换机侧读取 55 个有效 RX 和 2 个 LLDP 邻居。两个 FIT-AP 直连入口分别返回认证失败和 Telnet 握手超时。AP 侧现场成功写入仍为 BLOCKED。FleetPing 产品 worker 对 AC 和交换机收到 10 个正常回包，警告为 0，停止后 worker 数为 0，采样计数保持稳定。

原始结果在 Workspace 的 test-data/NetConsole/v124-synthetic-design/live-hcl.json、live-hcl-optical-second.json 和 live-hcl-fleet.json。两侧光衰回放及数据库证据见 OPTICAL_ENDPOINT_SOURCE_ACCEPTANCE.md。
