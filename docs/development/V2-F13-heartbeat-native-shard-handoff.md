# F13：C05 Heartbeat 原始分片的受信交接

## 实际入口

`HeartbeatSupervisor → FleetPingSupervisor → HeartbeatV2Output(COLLECT_ONLY)` 继续使用原有 fping 工作器和持久化回执。工作器启动前写入 roster，明确 MR、PRIMARY/BACKUP 或未知地址角色，按完整 roster 产生稳定的 Source；每次会话/进程代际另有其身份。工作器优雅停下后，才可由现有 C05 冻结已确认的连续原始回执范围。非正常 EOF、写入失败或进程强退可能留下原始前缀，但没有封段就不允许交接。

受信发送侧以独立登记的 `HeartbeatShardOrigin`（站点别名、完整 StreamKey、精确原 roster）调用 `export_native_heartbeat_shard`。沿用现有 C14 格式 `netconsole-v2-sealed-raw/v1`；暂存副本通过完整校验才发布，不更改原档、不覆盖目的地。接收侧以自己的明确站点别名、权威 UUID、独立来源登记、发送方全档和有序回执 SHA-256 调用 `verify_native_heartbeat_shard`。同一只读文件描述符逐条验证原始字节、长度、顺序、记录类型和完全匹配的描述符；不解压、不写接收库或投影。只允许本运行私有 TEST 目录和有效原生 COLLECT_ONLY 封段；不导入归档内声明的新信任。

## 严格语义

- 合并 stdout/stderr 行 **不是** ICMP、以太网帧、设备状态或历史 NDJSON。每条未知内容仅显示类型 `process_output_bytes` 和角色 `UNKNOWN`；主/备身份在受信 roster 中独立。相同内容在不同序号上是两次原始观察，不按内容去重，也不从 stdout 推断设备身份。
- 这一受限交接只接收单一 LF 结尾的可核验记录，最多 32 个目标、4096 条、每条 64 KiB、16 MiB 原始负载。未收齐的一行可能被 C05 **原样**落盘，即使正常关停取得本地代际封段也不会被 F13 当完整交接记录；不截断、不丢弃、不补 GAP 记录，不发这个 ZIP。通过交接仅证明所登记原始回执完整，不能证明设备端、管道里未被读到的数据无缺口。
- 对照 8.6 冻结 `b8ae8de9`：旧 `collection_heartbeat_capture.py` 的 `nc.collection.heartbeat.stdout.v1` 是有限 synthetic probe，48 KiB frame，明确区分 oversized 或 unterminated 的 GAP 元数据；其 Bundle 是 `nc.collection.bundle.heartbeat.synthetic.v1`。两者与 C05 的原生代际/C14 不互换。旧业务 NDJSON 又是另一种历史结构化来源。F13 不把旧计数、GAP 或时钟填入新输出，不声称此范围具备离线解析输入（例如实际配置 timeout 或可信设备时间）。
- 只是业务内的受信交接核验，并非签名、认证或自动传输。未添加 OFFLINE_REPLAY parser、History/API/UI 新事实、后台采集或新的默认能力；F10 两源行为原样。真实设备、真实线路档案、正式库、Windows、长期运行和实际丢包仍未验收。

## 隔离证据

实际 Heartbeat 工作器读取完全模拟的原生子进程，核对主、备同一分片、非法 UTF-8 诊断、相同原文两次、回执序号与 ZIP 字节 SHA。独立接收运行输出报告与发送方原章相同；错站、主备互换、错误描述符、旧 JSON、标为 ICMP/猜测角色的记录、ZIP 截断均拒绝。一个独立进程在首条 Raw fsync 后退出，原始前缀仍在且没有封段，不能导出。另证工作器优雅停止留下的未结束行不会被当完整交接。
