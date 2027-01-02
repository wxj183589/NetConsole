# C16：Quick Ping 与 Syslog 产品采集同时执行

复现：在本项目 Linux 云开发依赖环境中执行 `python -m pytest -q tests/test_v2c_concurrent_product_sources.py tests/test_v2_quick_ping_product.py tests/test_v2_syslog_product.py tests/test_v2_collection_file_raw.py tests/test_v2_collection_engine.py`。测试仅启用 TEST、禁止生产写入，使用保留地址与合成数据；进程和 UDP/TCP 传输由模拟器替代，参与真实验证的是产品任务、调度线程、Syslog 接收处理和 Raw 持久化。Raw 回执位于同一隔离测试运行目录；受 8.6 POSIX 旧防护约束，临时传输目录独立位于 `/tmp`。

- 固定六个 Quick Ping 目标，阻塞首次持久化的确认。观测到四个实际 Quick Ping worker 与一个 Syslog UDP 持久化线程同时进入持久化，两个 Quick Ping 目标仍等待，未启动第五个 fping worker。保持 Syslog 阻塞时，解除 Quick Ping 阻塞，六份 Quick Ping 数据均完成落盘；随后解除 Syslog 阻塞，两份数据按接收顺序落盘并可正常停止。
- 同一站点但分离来源、会话、代次与序号；同一 MR 的 PRIMARY/BACKUP 保持独立。刻意给不同来源传相同原始字节，仍保留不同的观测及回执。回读核对八份数据；错误流键或缺失的 Syslog 序号不可读取。
- Quick Ping 按 **fping 合并进程输出** 留证，不是 ICMP 原始帧。Syslog 此处保留 **UDP 应用载荷**，不是全部 UDP/IP 传输帧。Syslog 端口/对端信息独立保留，不据此推定设备身份。纯采集关闭两边的旧解析/投影，Syslog 不使用旧写盘或解析队列。
- 模拟 fping 子进程 EOF 仍显示真实产品任务失败，不能描述成一次正常现场采集；已收到持久化回执的六份数据全部可重放。另验证无 V2 注入的实际旧 Quick Ping 解析、旧 Syslog 入队落盘，不触发 V2 sink。

此次验证是两个实际产品采集切片在同一进程中并行，不等同于一个统一 UI 按钮启动、对潜在所有协议的系统总并发或压力极限、Windows 环境或现场验收。
