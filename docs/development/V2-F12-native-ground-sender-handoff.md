# F12：原生 Ground 采集侧见证与独立交接

## 实际入口与边界

- **Syslog**：在隔离 POSIX TEST 中给既有 `SyslogUdpReceiver` 显式注入 `witnessed_syslog_capture`，沿用 C06 原生接收回调、`COLLECT_ONLY` 及 Raw 持久化。现有 runtime 提供实际读取时钟、peer 地址/端口、收取次序、TCP/UDP 和采集运行；不是从消息正文、对端声明时间或收到的 ZIP 反推。默认接收器未被打开，普通采集行为不变，没有新的 HTTP 权限。
- **Quick Ping**：继续沿用实际 `QuickPingService` 进程输出和 F05 的当时主机时间/timeout 见证；受信导出在每条见证都有效、原始代际已封段且符合 2–32 条限制之后进行。
- 两者均先持久化 Raw，再写入原始采集见证。见证在私有 TEST 路径内，不属于 C14 ZIP、业务数据库或应用缓存。若 Syslog 见证失败，runtime 将已匹配的 Raw 回执计为落盘，并另记原始见证未确认；不宣告数据可交接、不调用业务解析，也不把 Raw 说成未保存。若 Raw 已存在但见证缺失，无论更换时间/peer 序号或重试相同输入，都不追填。已存在同身份且完全一致的见证允许幂等确认；相同内容但独立观测序号仍各存一条。Quick Ping 同样不为已有的 Raw-only 输出补造采集凭证。

## 受信出厂材料，不是签名

1. 受信采集侧明确配置并封段，分别调用 `export_witnessed_quick_ping_batch`（须由持有本次原始目标作用域调用）与 `export_witnessed_syslog`（一次一条，明确原始键）。这两个调用复核原有 Raw 回执、发送方封段与存档见证。只向所在隔离运行的独立转移目录写新 ZIP；原文、原回执、已存在见证和已导出的 ZIP 不覆盖、不改写。验证与发布之间若已确认的封段发生变化，原导出接口拒绝发布。
2. 数据 ZIP 与权威凭据分开提供。受信发送方直接给出对应 `archive_pin`、Quick Ping 每条原始见证及独立摘要，或 Syslog 经采集侧核验的 `origin`。额外的 Syslog witness SHA 供采集侧追溯；接收侧用可信的 origin，而不是对方跟随 ZIP 提供一个摘要就认作授权。独立接收工作区复用 F10/F11 的严格校验、预检、分别 OFFLINE_REPLAY 和 Ground History。
3. 摘要检查不是签名、身份认证、自动安全传输、线路数据真伪或 10 号线可信 SHA 缺口的替代品。没有开放端口，没有正式现场或 Windows/生产库验收；也没有跨源事务或推断状态因果。

## 一键运行

在 Linux、Python 3.13+、已装项目测试依赖的隔离环境运行：

```text
python scripts/dev/run_v2_native_ground_acceptance.py
```

入口覆盖云端 **32 条快 Ping + 1 条 Syslog**：真实 Quick Ping 工作者读取模拟子进程；真实 Syslog 接收器启停并走既有 TCP 分帧，但 socket、监听和端口全部为无网络模拟。走两份真实发送端见证/C14 出包、独立接收与原有产品 HTTP 预检→显式重放→历史回读。再次在独立 PID 重建应用，核对各来源新增 0、33 条规范事实、原始/历史证据摘要未变。脚本不接收站点、外部数据路径或输出覆盖参数；强制隔离 TEST、禁止生产写与传统采集，不安装依赖。

脚本打印私有 TEST 运行目录，保存 `results.junit.xml` 和 `SHA256SUMS`。报告含实际投影计数、零 RTT/超时数量、两包校验摘要与冷进程重读结果，不留 Raw、采集见证正文或现场数据。失败返回非零，不标记 PASS。故障用例检查受信见证缺失/篡改、保留原 Raw、同身份复写冲突、真实接收计数，以及已有 Raw 的捕获上下文不得补造。
