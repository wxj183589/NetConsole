# V2-F16 · Online MR MESH / Channel Busy 原始分片独立交接

基线：`1cf42ddb27fef0a550c7380a4132bcc737b411a7`。范围：NetConsole NC，云端 POSIX TEST，合成 Netmiko 通道；原有产品任务默认行为不变。

## 产品调用及交接

- `OnlineMrCollectionService.run` → `OnlineMrCollector._start_repeat_thread` → `NetmikoShellConnection.run_repeat_stream` → 真实 worker 的 `read_channel` 调用。仅可信本机装配方在构造服务时注入 `MrMeshStreamCapture` 或 `MrChannelBusyStreamCapture`。两个原生来源必须分开运行、登记与交接，不使用一个请求同时绑定；普通产品请求不能提交路径、来源或凭据。Channel Busy 复用 MESH 的现有同一 Raw 路径，不引入第二套存储。
- 实际成功连接的 PRIMARY 或 BACKUP 选择预先登记的独立 V2 stream，不因目标字符串、局点同名或响应相同自动合并。不在一个 generation 内换路；两个来源不是同一全局原子提交。局点 UUID、设备稳定身份、来源 UUID、session/generation、实际 SSH/Telnet 路径和命令计划严格绑定。登记所含产品整数 ID 仅为发送端上下文，不当跨机身份键。Channel Busy 使用实际发送的 normalized radio 和间隔，并和 MESH 的 descriptor/selector 分离。
- 已解码的 adapter 文本在历史格式清理、拆行和 Legacy 业务处理前，按 UTF-8、原 CRLF、原片段边界写入，保留每次独立观察和本机接收时刻。上限 4096 项、单项 64 KiB、Raw 累计 16 MiB；限流发生在 Netmiko 返回之后。两个字节相同的独立观察仍保有不同序号。
- 只有本地停止命令写入成功、Legacy 异步写线程正常收口、adapter 成功关闭、产品记录正常 STOPPED、Raw/回执/描述重新核对并持久封段，活的发送侧调用对象才具备交接资格。异常中断保留已确认 Raw，不授权出版看似完整的前缀；手工 seal 不能替代实际产品停机资格。没有添加回溯为旧文件重建资格的办法。当前发送者进程退出后可以审计既有已发材料，但不支持另起进程从 C07b 旧 Raw 补发新的交接见证。
- `OnlineMrCollectionService.export_v2_repeat_handoff` 通过 `export_native_mr_repeat` 复用 C14 封段，验证本地对象持有的确切 seal 后发布独立封段档案供接收方只读复验；返回 origin、收据有序摘要及整 ZIP SHA-256。接收方应从发送侧独立受信渠道取得、登记这些信息，不能从接收 ZIP 自证；这不是签名/认证，也无自动接收及托管写入。收件者在自己的私有 TEST 运行下调用 `verify_native_mr_repeat`，只读复验整档、与外部登记完全相符的描述、格式、角色、顺序、SHA-256、UTF-8 及每条尾部记录。失败无提取、写盘恢复或部分发布。严禁传入真实现场原文至源码/交付物。

## 语义边界

MESH / Channel Busy 片段是 Netmiko adapter 的已解码文本，不是 SSH/Telnet 网络包、完整命令响应或能独立解析的观测业务帧；命令组是当次计划，不能为每个片段确认实际属于哪条命令或生成设备时钟。控制字符写入成功只证明本地 API 返回成功，不代表设备确认、输出 EOF、设备可达或物理无丢失。没有离线 History/拓扑/信道使用事实，旧历史 JSON、日志或空白也不会升级为原帧。旧 C07 switch-history、MESH/Channel Busy 默认采集、Quick Ping、Syslog 和 Heartbeat 的默认安装不受影响。

## 可复现证据

`tests/test_v2f_mr_repeat_transfer.py`：实际产品入口对 MESH/Channel Busy × PRIMARY/BACKUP 的四种模拟各捕获三条，含两条重内容、跨语义行、CRLF/多字节分片；独立接收运行及独立进程验证。验证精确字节、顺序、整档摘要、拒绝错站/设备/角色/模式/SSH与Telnet/间隔/radio、损坏 ZIP，和结构合法 C14 中末条破坏合法 UTF-8/历史 JSON 顶替/串角色。断开、停止写入失败、Legacy drain 失败、adapter 关闭失败及工作进程第一条落盘后退出保留原字节、不出版前缀。合成备用地址和假凭据，不访问现场或真实历史数据，不接用户 Windows 或正式数据库，不打包发布。

云端执行：F16 最新产品交接回归 13/13；F16 与既有 C07/C07b 组合 24/24；扩大兼容组 204 个通过，1 个未改的 fping Windows 工具目录发现用例在 Linux x86_64 入口拒绝运行，不能算 Windows 验收。架构门禁 12/12、0 finding、0 waiver；变更文件 Ruff 与 Git 空白检查通过。
