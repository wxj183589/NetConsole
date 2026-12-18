# F14：仅用于独立已登记 Heartbeat 分片的原始读时见证与离线资格

## 真实链路与可信来源

`HeartbeatV2Output(timed_witness=True, mode=COLLECT_ONLY)` 需由隔离 POSIX TEST 启动显式注入。原 `HeartbeatSupervisor → FleetPingSupervisor → run_fping_v5_json` 原生工作器从已启动进程按二进制读取合并 stdout/stderr；使用 runner 已有的 `persist_timed_output` 传递**原始读完该记录时的带偏移主机时间**和**本次启动传给 `-t` 的 timeout**。两者不取自归档内容、atime、Raw 回执纳秒、当前配置或重放电脑时钟。

版本独立：`netconsole.heartbeat.fping_shard_timed.v1` 使用另一个 Source 标识、注册描述符、选择器。未显式启用时，F13 未计时分片、原标准采集、历史 NDJSON 和 F10/F11 双源默认均不变。新启动本来就无业务 parser；先确认 Raw，再在私有 TEST 目录写原始见证。见证绑定 StreamKey、观测序号、Raw 对象长度/摘要及原回执主机纳秒。见证写失败保留 Raw 和原序号，阻断完整封段/资格；已有 Raw-only 不能借新的读时或 timeout 回填。

受信采集侧可使用 `export_timed_heartbeat_shard` 为有限的 1–32 条、2 MiB 以内完整封段提供已核验的 C14 ZIP 与逐条见证。见证/摘要及来源配置由受信发送方独立给出；不装进 ZIP、不接受由收到的包自己生成的信任，也不等于签名。最小接收入口 `qualify_timed_heartbeat_shard` 检查活动隔离范围、站点、原始 roster、整包和有序回执摘要、每条独立见证、LF 完整性后，才对合格记录调用现有 `parse_fping_v5_json_line`。整个过程只读，不提取压缩包、不写库、不挂新的默认入口。

## 能判断与不能判断

- 只认已登记且角色明确的目标地址，合格响应的目标、fping 序号、RTT、大小、结果、parser 标记和超时均与在线 parser 采用同一规则。零 RTT/大小可为 0；明确超时保留 null RTT/size。解析得到的是**单次声明结果**，不是设备通断或因果关系。不会重排、补洞或重放在线业务投影。
- 字段重复、非有限数、未知目标、真实合并诊断、非合法形状或类似 GAP 的结构保留 Raw，不产生 probe 结果；分片读取时钟仍只是可信的主机读时。因为原 runner 合并两个通道，记录从来不标成“纯 stdout”或 ICMP 帧。
- 原文本里的 `timestamp`、`probe_timing` 及计数仅随 Raw 保留，非受信设备时钟，不用来补时间、丢包或端到端时延。无封段/截尾或缺少最后一个见证时不返回部分资格，也不伪造 GAP、掉线、设备时间或观察。
- 这是孤立云端合成验证，不是 Windows/native fping 二进制、现场设备、真实性背书或正式发布/正式库的验收。

## 验证

真实 worker + 模拟子进程走 COLLECT_ONLY，再以同一输入及同一仿真读时启动实际 STANDARD 工作器，测试在在线业务排序前逐字段比较（包括真实 `-t`、主备、序号、0 ms、超时 null、读时间、parser backend/raw type/error）。激活另一个接收运行时逐条核验，检查错误见证摘要、晚条错绑定及旧类型拒绝，Raw/ZIP 不变。写见证失败时保留已确认前缀但不发布封段；正常停止收到的未终止行同样只能留为 Raw。完整性、异常接收与设备实测不在此阶段画等号。
