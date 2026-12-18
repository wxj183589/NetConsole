# C07b · 车载 MESH 实时重复流持久化（隔离）

实际调用链：`OnlineMrCollectionService.run → OnlineMrCollector._run_streaming_collectors → _start_repeat_thread(TASK_MESH_LINK) → NetmikoShellConnection.run_repeat_stream`。仅可信本地控制器显式注入 `v2_mesh_stream=MrMeshStreamCapture(...)` 才启用。不是 AC Mesh-Link，不读旧包代替现场采集，也不是 C07 的 switch-history 命令。普通运行模式和旧产品入口不变。

- 在 `read_channel()` 之后、文本规范化、拆行、实时事件及 Legacy 解析之前，逐个把 Netmiko 已解码片段按 UTF-8 原样写入 V2 Raw。类型为 `cli_stream_fragment`，不是 SSH/Telnet 数据包、完整 CLI 响应或完整 MESH 业务对象。主机收取时间并非设备时间；记录的命令组是这条流的固定计划，不推断某个片段属于哪条命令。产品显示与既有解析保持兼容。
- 与 C07 一样绑定真实成功的 PRIMARY/BACKUP 候选路径和各自的 V2 stream。设备/site/代次由可信控制器传入并做 TEST/作用域检查。每代只使用一个成功角色，不能切换后继续写入旧流；其它角色不写入空数据。独占声明防止覆盖旧代次。描述记录切片类型、角色、传输协议和固定命令组，不写账号、口令或地址。
- Raw 同步确认后才进入业务调用。单片段不超过 64 KiB，单代最多 4096 个、累计 16 MiB；有限 Legacy 解析积压达到上限时停止并显式报错。上限在 Netmiko 返回后检查，不宣称限制其内部读取分配。断开、写盘失败、类型/容量不符或 Legacy 分发异常，保留可见的已确认前缀，不退回无回执路径、不发布完整封段。此次不做自动轮转、续采或合成 GAP。
- 正常停止核对已确认序号、完整 Raw/回执与描述摘要并封段。封段只能证明已接收并确认写入的前缀完整，不证明现场无丢帧或整个采集期有回放证据。异常仍可从原始回执有界复核。实际链路测试均为模拟 Netmiko 通道；未连接任何真实设备，也未验收 Windows。
