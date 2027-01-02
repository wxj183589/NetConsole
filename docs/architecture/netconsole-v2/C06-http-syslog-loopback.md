# C06 · 现有 Ground HTTP 到实际 Syslog 工作线程：TEST 接线证据

`test_v2c_ground_syslog_loopback_product.py` 在合法隔离站点启动真实产品 FastAPI。测试仅通过既有可信 `GroundV2Wiring.capture / CapturePorts` 登记本地合成输入。HTTP 不接受源路径、监听地址或任意传输配置；无正文的旧启动仍被隔离模式拒绝。测试发射器、期望字节和端口白名单断言全部在测试树，不新增产品启动器或网络策略。

实际产品 `SyslogUdpReceiver / SyslogV2Capture` 在 OS 分配的 IPv4 回环端口获取 UDP 应用层数据，由源工作线程确认 TEST FileReceiptSink 后回传真实回执。Ground 路径只重读核对回执和 SHA-256，保留源端真实接收时间，不重复写入，不把数据当作网络报文或设备时间。成功时正常停接收器并核对封段；第二条写入失败时实测 `2/1/0/0`，保留首条原文，不生成完整封段。测试阻止旧业务解析、任意连接以及非回环端口，包含 NUL、无效 UTF-8 和 CRLF 原文比对。

该证据证明现有产品入口和实际接收器可由可信控制器接线，不代表默认 STANDARD 已切换、自动产品采集配置已实现或现场监听已验收。无 Windows、正式数据库、现场设备或外部网络验收。
