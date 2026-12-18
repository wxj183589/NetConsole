# F04：离线接收一条 Quick Ping 原始进程输出

**结论：单条 Raw 接收已验证；未实现 Quick Ping 历史重建。** 仅限已登记的私有 POSIX TEST 环境，不是网络传输、Windows 或现场验收。

- 发送端真实代码入口为 `QuickPingService._run_target` → `QuickPingV2Output.bind` → `run_fping_v5_json`。F04 测试替换子进程，不运行可执行文件，不连设备。收的是合并的 stdout/stderr，不是 ICMP 帧。模拟子进程意外 EOF 仍按失败结案；此前已收到原始回执的记录可由测试交接方单独封段，并不意味着任务正常完成。
- 内部隔离接收入口：`netconsole.application.rail_transit.v2_quick_ping_transfer.adopt_quick_ping_output`。输入是已复制到接收方私有暂存目录的原生 V2 ZIP、独立的归档 pin、站点映射和 `QuickPingOriginPin`。来源 pin 由发送任务的 scope、观测键、内容摘要/长度和回执时间组成；不能从收到的文件反向生成。接收方复算 v1 的 MR、角色和 IP 来源标识，核对 run/session、generation、序号、内容、selector、格式、角色和回执时间后，才原样恢复一个已封段的 Raw 对象及回执。未修改发送方格式和通用读取器。
- 来源名和 IP 不会被添加到原始回执；调用方必须保留独立的来源交接记录。此接口不自行搜索输入、不写业务库，也不注册 HTTP 或默认执行路径。
- 产品 fping 解析器需要采集当时的接收时间字符串、timeout 配置等输入，但 F04 交接未提供这些完整证据；不解码、不投影历史、不用当前配置推测。即使字节形似 JSON，也不把历史结构化记录收作新采集；无效 UTF-8 诊断同样不丢弃。
- Heartbeat 具有独立的多目标分片描述符，接收前角色为 UNKNOWN；不能套用 Quick Ping 单目标路径。多记录、Heartbeat、混合历史包、真实跨机传输及业务历史重放仍待验收。
- 测试：`tests/test_v2f_quick_ping_receiver.py`，含 v1 来源身份回归、PRIMARY/BACKUP、重复接收、完整 seal、原始字节与序列化回执对照、错误站点/角色/会话/源类型等拒绝；既有 F03 Syslog 和 Quick Ping 产品回归未变。
