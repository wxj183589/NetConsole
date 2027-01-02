# V2-C02：实际轨旁 H3C 采集中的逐命令持久化

现有业务入口 `collect_trackside_optical` 在完成目标筛选后，经原有工作线程、连接选择和 `H3CTracksideSwitchAdapter.collect` 执行。启用 C02 时，每收到一条完整命令响应就提交一次，成功返回才继续下一条命令。原有接口、光功率、LLDP 业务解析仍由原解析器执行。ZTE、FIT-AP 直连、AC 及通用终端不在此切片范围。无配置时使用原路径，不改变默认命令、并发或归档。

**隔离启用条件：** `NETCONSOLE_RUNTIME_MODE=test`，`NETCONSOLE_ALLOW_PRODUCTION_WRITE=0`，显式的 `NETCONSOLE_DATA_ROOT` 位于仓库隔离运行目录。指定 `NETCONSOLE_V2_H3C_SITE_KEY` 为本任务实际局点键，`NETCONSOLE_V2_H3C_CAPTURE_ROOT` 为预先创建的、当前用户拥有且权限 0700 的独立 /tmp 子目录。局点或数据库路径不符则在启动任务前拒绝。这不是连接设备的验收指南；云端验证仅使用内存模拟连接。引擎可显式传入同一接口 `CommandSinkFactory(site_key, session_key, device_uuid)`。现有局点/会话键不是自动推定的全局 V2 UUID。

**证据类型：** `cli_response_text` 是命令适配器给出的解码文本，UTF-8 写盘，保留文本内换行；不是 SSH/Telnet 线上字节。保留采集顺序、命令、接收端 UTC 时间、设备标识、实际选用的传输协议、页数、尝试序号。设备未报告时间则为空；失败只保存异常类型，不落可能涉及认证信息的异常明文。空文本与失败无文本严格区分。分页中断不冒充完整响应。

**回执与恢复：** 按局点、设备、会话、命令序号寻址；元数据与文本置于同一有界文件，记录响应 SHA-256 及整体摘要。合作进程在锁内创建并 fsync 文件，原子发布、fsync 父目录后才返回成功。重复提交同一事件无变更，相同键证据有差异则拒绝覆盖。一条写入失败后停止该设备后续命令；前面已确认的响应不回滚。通过 `IsolatedH3CJournal.read` 在新进程中独立读回并复验；这里没有声称已接入整套 V2 Catalog、自动恢复采集、Windows 持久性或通用异步解析。

测试 `tests/test_v2c_h3c_command_capture.py` 覆盖真正的业务入口+隔离 SQLite+模拟 SSH/Telnet 连接矩阵（实际连接配置选择、驱动、端口及逐响应传输标签），两条成功后断连、进程异常退出与重读、取消时保留刚返回的完整响应、业务解析异常、持久化失败、重复/冲突、局点隔离、禁用与错误配置。未访问现场、未修改正式库。
