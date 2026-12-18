# F06：单条原生 Quick Ping 输出进入隔离 History

**范围**：以 F05 的独立采集凭证为前提，真实 Backend 的 `POST /api/rail-transit/ground-unattended/start`、模式 `OFFLINE_REPLAY` 能把一个可解释的样本写入已有 V2 History。不是现场验收，不改变默认产品装配或数据库结构。

## 调用与归属

- 手工受信的 TEST 启动装配：`GroundV2Wiring.for_received_quick_ping` 先校验私有接收运行目录、Shadow schema/site，以及独立的 ZIP pin、来源 pin、采集凭证 SHA；复用 F05 还原和读回原始输出的同一逻辑。API 不接收归档路径，不能借此执行采集。
- 回放路径复核原始回执和封段；Catalog 以完整观测键登记 process_output_bytes、PRIMARY/BACKUP、Raw SHA/长度及原始采集凭证摘要。解析使用 F05 的既有 fping 解析器和原始主机读取时间、timeout。未识别的诊断行返回解析失败，不产生可用性或 RTT 事实。
- 一个原生输出样本存入现有 History.fact，kind 为 quick_ping_sample，subject 是 **source UUID，不是设备 UUID**；事实以站点、来源、会话、代次、观测序号、种类、主体和解析版本标识。记录主机读取时间、目标、原生序号、ok、RTT、超时参数、size、error、backend、原生类型、来源 MR 标识、地址角色及证据摘要。device_time 为 NULL。不把单次超时投影成设备 OFFLINE，不将输出当成 ICMP 帧。Dynamic 的重建显式排除该样本。
- Raw、Catalog、事实分步确认，不声称跨文件原子性。History 写入失败保留可重放证据；重试后只增加一次。冷启动重复回放先按独立凭证和原文重新计算并逐字段核对既有事实，冲突不覆盖。此单条路径不提供持久化的解析失败队列。

## 独立验收

模拟进程输出，真实 Quick Ping worker、受保护的应用启动/回放路由和既有 SQLite Repository。每种输入使用独立接收运行。模拟 EOF 不是一次健康生产任务的证据。

|模拟原文|字节|Raw SHA-256|单个 Catalog 条目的事实数（首遍 / 冷重放后）|
|---|---:|---|---|
|PRIMARY resp，seq/RTT/size 均为零|58|f7a779b8a6570aa4cdecab107e1dd83588c6b2e82e934fa1841380564c4a2111|1 / 1|
|BACKUP timeout，seq=7，RTT/size 为 NULL|41|efdbb72aeb2f168115137d784efe597b7a6b14f2368add36a46558279ace77c6|1 / 1|
|BACKUP 非 UTF-8 诊断行|12|2a6a9ada955cdc0cf854cbc4d23aa35ce50352460bef78c35fc2161a94586f5a|0 / 0|

重复回放后，独立读事务核对 Catalog/事实行数、字段，关闭的 History 文件 SHA-256 不变。校验两端 ZIP 摘要、原始输出字节、封段及目标角色；测试篡改凭证、归档摘要和错站冷拒绝，并注入一次事实写入异常后重试。52 项相关 pytest 通过，原架构门禁 12/12（零豁免）。

**未验收**：本项没有提供 Ping 的 History GET、Vue 页面、多记录查询、区间/设备状态推理、跨机器鉴权、旧 JSON 兼容回放、多来源关联、性能收益、现场设备或 Windows 验收。现有 Syslog History 路由不冒充 Ping 历史查询。
