# V2-C01 collection coordination contract

This is the protocol-neutral bounded engine; it is not a transport driver. The
protocol adapter supplies acquisition and enforces native per-read limits.
The product wiring will supply the durable data sink, parser, and idempotent
projection; no default legacy path is switched by this module.

| Mode | Acquisition | Confirmed Raw writes | Parser and projection |
| --- | --- | --- | --- |
| STANDARD | explicit adapter, finite plan | required before parse | required (synchronous first slice; async C11 follows) |
| COLLECT_ONLY | explicit adapter, finite plan | required | refuses these capabilities |
| OFFLINE_REPLAY | forbidden | no writes to original Raw | requires known durable rows from a scoped replay reader |

Every job has a bounded source/stream, positive sequence window, cooperative
stop token, deadline and admission slot. At most one accepted response is
held by the engine per slot, plus bounded parser/adapter prerequisites. Fixed
budget defaults are not product device-safety limits or measurements. No
internal queue; admission returns BUSY. Retry only explicit recoverable errors
before a response is received, and never advances the sequence for a retry.
The stored format and role are supplied by the adapter: decoded text, captured
wire frames and historical records are distinct. Per-response receipt must
match its exact observation and site-scoped content hash.

Once an adapter returns a complete bounded response, stop/deadline is observed
after confirming that response's persistence. A storage failure is explicit
and prevents advancing to the next command; the caller is responsible for
durable stop/sealing log and retry/resume. A parser failure cannot undo the raw
receipt and does not imply that the network failed. The offline reader must
revalidate persisted authority, binding and payload before yielding; the
engine checks content/identity, scope and increasing sequence again, and the
projector must key by observation and parser version in its local transaction.

Current tests cover ordering, exclusion, mode capability denial, byte limits,
clock/sequence boundaries, exact digest, cancellation, retries and concurrent
admission. No device connection and no direct production or installed runtime
dispatch. Required later: a supervised C11 queue, actual protocol entrypoint
wiring, explicit GAP metadata, runtime resource telemetry and product E2E.


## 交换机端口 RAW_ONLY 原因只读契约

新产生的原生交换机端口采集在原文已保存而 Facts 未发布时，可将已明确识别的原因写入现有 Tasks 的 error_code。只保存以下稳定枚举，不保存设备回显或异常消息。

| 枚举 | 含义 |
| --- | --- |
| SWITCH_PORT_INCOMPLETE_PAGING | 必需命令回显仍有 More 分页标记 |
| SWITCH_PORT_MISSING_COMMAND_EVIDENCE | 必需命令响应缺失或全空白 |
| SWITCH_PORT_COMMAND_FAILED | 设备回显命中既有命令执行失败判定 |

认证后的 collection-history 列表和 collection-tasks 精确查询，仅为 SWITCH_PORT_INVENTORY 的 RAW_ONLY 记录返回可空 unpublished_reason。查询按已选 Task / Session 对读取现有 Tasks，仅输出白名单枚举。缺少可用 Tasks lease、旧异常类型名和未知值均返回 null，不从 Raw、Current 或异常文本推断。旧客户端可以忽略新增字段。其他领域的 DTO、终态和返回结构不变。

本契约不迁移数据库、不回填旧记录、不修改原文及回执、不更新旧 Current，不把 RAW_ONLY 当作成功发布。正式设备详情通过既有统一历史组件显示枚举对应说明，并按精确 Task 打开原文。导出与机器回传维持原契约，未携带原因的历史继续显示具体原因未记录。


## PC-10 Syslog TCP 优先 UDP 兼容

这条规则适用于 V2 无人值守正式产品，不改变旧版或当前隔离 TEST 的默认行为。默认监听 0.0.0.0:514、TCP 和 UDP 同开；两种协议各用自己的 Socket，共用唯一可编辑地址及端口（整数 1–65535），至少开启一种。界面只显示一个地址、一个端口和两个独立开关。使用现有统一任务配置持久化，重启时读取；运行中修改通过受控停止、排空及重新绑定生效，端口不能作为设备整数 ID、历史或存储路径的一部分。仅按设备能力选 TCP 优先、UDP 兼容，设备目标端口与接收端一致，不未经授权修改设备配置。

- TCP 复用既有有界监听器和分帧器。按 [RFC 6587 §3.4](https://www.rfc-editor.org/rfc/rfc6587.html#section-3.4) 处理字节计数及 LF/CRLF 分隔，不能把一次读取当一条；字节计数可包含消息内换行。并发连接、每帧长度、接收缓冲、等待时间和待写队列分别设界，登记连接、掉线、拒收、超限及未完整尾部。接收线程按共享入口的容量同步提交，在写入饱和时停止继续读取，必要时带原因断开；TCP 传输确认不是 Raw 持久化回执。明文用于获准的隔离设备网络兼容，不把它视为来源认证；设备支持时优先用 TLS 保护传输。
- UDP 继续复用 Windows 原生收包。每数据报独立交付；区分可确认的截断、应用队列溢出及操作系统提供的丢包计数。平台不能获取的计数标为不可用，不解释为零。接收缓冲和批量大小有界，不能用无限驻留换取表面无丢包。
- 一次启动只有一个 Syslog 任务。启用的任一协议绑定失败时，另一协议保持运行，任务标记部分可用，并独立提示该协议失败原因、允许单独补绑恢复；若两种均不可用则标记不可用。分别显示监听、连接数、接收消息／数据报数和字节数、异常、可检测丢弃、队列溢出及实际 Raw 持久化。防止一边流量或背压无限占用共享队列份额。采用受控配置而不自动修改 Windows 防火墙；Windows 验收明确检查 TCP／UDP 入站条件和拒绝提示。
- 两种传输汇入同一个受管入口、同一个局点整数身份与接收序列、同一份原始字节 Raw 和持久回执。记录传输种类、连接或数据报来源、设备时间及接收时间。只有 Raw 已确认才交由同一 RFC 3164／5424／H3C 解析及 MR、MESH 投影写 Facts；解析失败仍保留 Raw。同一设备通过两种协议或换端口时维持同一整数身份和历史关联，不因内容相同擅自去重。资源压力优先保住 Raw，推迟非必要派生和压缩。
- 停止时先停准入，停止读取并关闭连接，再有界排空已接纳数据、确认回执后归档；未确认尾部保留异常状态，不能清零或标成完整。原生 Windows 应验 TCP/UDP 同端口、两协议混合设备及同源、单协议占用与独立恢复、粘拆包、多连接及重连、UDP 突发、截断与背压，再验整数身份、Raw/Facts、Electron 真实调用、停止归档及重启读回。传输测试不能代替后半链路验收。

### PC-10 D12：整数 Electron TEST 子进程

只有未打包的已授权整数 TEST 子进程可以登记一项采集。可信启动握手必须同时声明整数局点、该进程启动编号及本次采集三种整数编号；采集专用的一次性启动能力独立于桌面会话。不提供该能力时不安装采集路由。错误局点、错误进程、错误能力或未认证请求均不能创建采集目录、绑定监听器或改变现有会话。启动能力在首次获准启动尝试时即消费，停止及退出会撤销未使用的能力，不向 UI、日志或接口返回能力。

首次启动只允许在该 TEST 局点的 `integer-syslog/{run_id}` 原子创建新目录；已有目录不覆盖、不重开写入，失败现场保留。TCP/UDP 共用一个临时高位回环端口，两个传输共用 Raw/Facts 收据，状态口仅报告确认数量。用户停止和子进程退出均确认有界排空，排空未确认不报告正常退出。D12 不改变正常产品入口、默认监听配置或生产数据；尚不提供界面触发、正式归档封段或跨子进程续写。D11 同一隔离区的 Raw/Facts 冷读证据不是 D12 续写验收。

D13 在 TCP/UDP 共用的串行接纳点才分配顺序号；同一时刻只有一个帧进入 Raw、收据与 Facts 写入，不新建队列，也不持有全局生命周期锁执行写入。收到停止后尚未得到接纳的帧明确拒绝；已接纳帧继续确认或报告失败，超时排空不能视为已归档。隔离 TEST 收据每轮最多 256 条，超额在 Raw 变动前拒收并标记不可用；已确认前缀可冷读。状态中只统计应用可观察的拒收，不将未知的 UDP 系统丢包当作零。该上限不是生产配置。真实写入、发布或排空失败在端口释放后仍保留，不用 STOPPED 掩盖。
