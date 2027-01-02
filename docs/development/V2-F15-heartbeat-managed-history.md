# F15：托管 Heartbeat 原始分片的产品离线重放与历史读取

## 三个边界

1. **首次接收**：仅受信启动的 GroundV2Wiring.for_received_heartbeat 可登记完整的 F14 计时分片。先按独立整档 SHA-256、有序回执摘要和每条原始读时/启动超时见证校验 C14，同站点匹配。通过才将原字节、回执、原 roster 描述符和封段写入本机独立、私有 TEST Raw 存储。现有批接收日志在故障时保留已有证据，不修补已有冲突。只有本机落盘后，才用不可覆盖的接收凭据记录首次整档摘要、原回执摘要、逐条见证摘要以及接收运行作用域；这不是签名。
2. **托管重开**：for_managed_heartbeat 仅打开已经存在的托管存储，要求仍由受信侧提供原登记与逐条见证；核对本机接收凭据、原封段、有序回执和见证。不创建缺失位置、不自动续补签收凭据、不从 Raw 反推新的整档 pin；没有收件 ZIP，也不声称本次重新校验 ZIP。定位依据为 site/source/session/generation/sequence 和本机托管 Raw 目录，不是 staging 文件路径。
3. **产品重放/读回**：同一既有 Ground 的 POST /start + OFFLINE_REPLAY（明确站点）执行此**独立单源**登记。重放前后重新核对本机完整 Raw 和逐条见证，在统一 Shadow History 同一事务写齐 Catalog 与实际合格 HEARTBEAT_PROBE。诊断只登记 Catalog，不计入 parsed/projected。错末条、已有半批、错站/之前凭据错误、来源或内容冲突均不修改既有事实。明示的安全重试要么首次登记该完整批次，要么本次新增零。这个同库原子性**不**覆盖 Raw 与 SQLite 或跨源。

## 实际入口和语义

归档页只在匹配站点、Heartbeat 功能开关及后端显式能力同时存在时出现“读 Heartbeat 证据”。调用原 GET /api/rail-transit/ground-unattended/history?projection=v2_heartbeat&data_type=heartbeat&expected_site_id=…，支持 1–32 有限分页、捕获序号正/逆，按精确 MR 或 PRIMARY/BACKUP 筛选（仅合格探测），可用原 Capture Session UUID 再限制。即使只读第一页的一条，也须先重新校验全部受管证据和同一 History 快照；失败不读旧索引、不补写，不缓存。现有 /heartbeat 实时/旧回放摘要、F10 双源与 F13 未计时 Raw-only 合同保持。

已登记地址实际回复和一次超时分别显示 REPLY/TIMEOUT；零 RTT/大小保留，超时 RTT/大小为 null。未识别诊断仅显示“仅原始输出，未生成探测事实”，无地址或角色归属。输出时间只是记录过的主机读时，不补设备时间、在线/离线、丢包或跨源因果；Heartbeat 专用事实不进入 Dynamic 当前状态。

## 证据与限制

- 现有 Heartbeat 工作者 + 合成子进程，在实际 FastAPI 产品入口接收 9 条原始输出（3 条合格事实、6 条 Raw-only）；主备与 0/NULL 和完整序号用实际 /history 字段对照，未写入旧产品库。纯诊断批次为 1 条 Catalog、0 条事实。
- 无收件 ZIP 的冷进程重开查询仍逐字节验证原托管记录；重放新增 0，History SHA-256 不变。故意破坏末条见证、托管回执、描述符、首次归档 pin 或本机接收凭据时不返回部分事实、不修复。接收凭据写入失败保留 Raw 不授予托管续开；必须以原始全档 pin 显式重做首次接收。
- 在实际 SQLite 事务写入第二条事实时终止进程，托管续开如实见零行并可安全重放；不声称单靠前端去重或通用跨库事务。挂载 Vue 验证主、备和 Raw-only 分别显示、错末条全页拒绝。
- 没有访问任何线路真实数据或设备，没有验证 Windows/Electron、长时运行或吞吐、没有改正式库或发布。
