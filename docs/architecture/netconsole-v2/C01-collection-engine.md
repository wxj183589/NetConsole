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


## PC-10 Syslog TCP 优先 UDP 兼容

这条规则适用于 V2 无人值守正式产品，不改变旧版或当前隔离 TEST 的默认行为。按局点及设备的型号、系统版本和能力选择传输，TCP 优先，不支持时采用 UDP；允许 TCP/UDP 对同一配置地址和数字端口同时监听。监听配置必须显式，不凭收到的 IP 自动确认设备身份，不修改现场设备。

- TCP 复用既有有界监听器和分帧器。按 [RFC 6587 §3.4](https://www.rfc-editor.org/rfc/rfc6587.html#section-3.4) 处理字节计数及 LF/CRLF 分隔，不能把一次读取当一条；字节计数可包含消息内换行。并发连接、每帧长度、接收缓冲、等待时间和待写队列分别设界，登记连接、掉线、拒收、超限及未完整尾部。接收线程按共享入口的容量同步提交，在写入饱和时停止继续读取，必要时带原因断开；TCP 传输确认不是 Raw 持久化回执。明文用于获准的隔离设备网络兼容，不把它视为来源认证；设备支持时优先用 TLS 保护传输。
- UDP 继续复用 Windows 原生收包。每数据报独立交付；区分可确认的截断、应用队列溢出及操作系统提供的丢包计数。平台不能获取的计数标为不可用，不解释为零。接收缓冲和批量大小有界，不能用无限驻留换取表面无丢包。
- 两种传输汇入同一个受管入口、同一个局点整数身份与接收序列、同一份原始字节 Raw 和持久回执。记录传输种类、连接或数据报来源、设备时间及接收时间。只有 Raw 已确认才交由同一 RFC 3164／5424／H3C 解析及 MR、MESH 投影写 Facts；解析失败仍保留 Raw。资源压力优先保住 Raw，推迟非必要派生和压缩。
- 停止时先停准入，停止读取并关闭连接，再有界排空已接纳数据、确认回执后归档；未确认尾部保留异常状态，不能清零或标成完整。原生 Windows 应验 TCP/UDP 同端口、粘拆包、多连接及重连、截断与背压，再验整数身份、Raw/Facts、Electron 真实调用、停止归档及重启读回。传输测试不能代替后半链路验收。
