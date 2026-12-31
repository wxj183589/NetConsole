# W330-04｜Syslog TCP/UDP 长驻资源生命周期审计

## 1. 结论

| 层级 | 状态 | 说明 |
| --- | --- | --- |
| 源码启动/停止逻辑 | PASS | 可定位 TCP/UDP bind、线程、writer、parser、压缩 worker 和停止结果。 |
| Product 统一 owner 证据 | PARTIAL | `ProductRuntimeSyslog`、Ground `SyslogUdpReceiver`、Integer TEST runtime 都存在，跨入口所有权未由本轮 Product smoke 证明。 |
| 异常/排空状态语义 | PARTIAL | 代码区分失败、未确认和最终化失败；需要 Electron/Product 运行日志。 |
| Windows TCP/UDP、Socket、句柄释放 | NOT VERIFIED | 当前没有 Windows 原生执行证据。 |

## 2. Ground Syslog 代码调用链

```text
GroundUnattendedSupervisor
 -> SyslogUdpReceiver
 -> UDP socket + optional TcpServer
 -> recv/TCP/writer/process/compression threads
 -> Raw writer + parser/projection
 -> health/drain result
```

证据：

- `src/netconsole/services/ground_unattended/supervisor.py:190` 构造 receiver；`:299-341` 在 supervisor close 中停止并要求成功，否则抛出 `Ground Syslog did not finish draining`。
- `src/netconsole/services/ground_unattended/syslog_runtime.py:1483-1509` 绑定 UDP、创建 `TcpServer`、设置 stopping event 和 enqueue 回调。
- `syslog_runtime.py:1542-1570` 启动 writer/process/receive/TCP threads。
- `syslog_runtime.py:1602-1645` 设置 stop、关闭 TCP server、释放 UDP socket。
- `syslog_runtime.py:1646-1779` join threads、flush Raw metadata/compression、检查端口释放、返回 `success`/`data_complete`/`alive_thread_names`。

这套实现有真实的资源清理代码，但本轮没有运行它。

## 3. Catalog/Product 停止证据

`src/netconsole/backend/v2_persistent_catalog.py:3844-3979` 的 `probe_shutdown()`：

- 读取 Syslog `stop()` 返回值；
- 读取 `shutdown_resources_released`；
- 将状态写成 `DRAINED`、`FINALIZATION_FAILED` 或 `UNCONFIRMED`；
- 在 `:3940-3968` 拒绝 active/pending scheduler、collector guard 或其他 owner 未确认的终态。

`src/netconsole/backend/electron_runtime.py:776-808` 在 backend server 退出后继续检查 drain；未确认时输出 `shutdown_failed` 并返回 4。这是失败保护，而非本轮 Windows 通过证据。

## 4. 风险与缺失验证

### SYSLOG-001｜P1：双协议 Product/Windows 重绑定未验证

复现方式：在 Windows 正式 Electron 中启用 TCP+UDP，同一端口发送两类报文；依次执行指定停止、全局停止、宿主异常退出和新进程冷启动；记录端口是否可重绑定、TCP active connections、UDP socket、writer/parser/compression threads 和 file handles。

当前缺失：本轮没有 Windows 进程/Socket/句柄日志，不能将代码路径判定为 Windows 通过。

### SYSLOG-002｜P1：不同控制面 ownership 未完成 Product 对账

`ProductRuntimeSyslog`（Product runtime）与 Ground `SyslogUdpReceiver` 皆有长驻/停止能力；`electron_runtime.py:402-418` 的 `IntegerSyslogTestApplication` 又是 TEST 入口。需要明确哪一个是正式 Product owner，TEST helper 不能作为生产证据。

### SYSLOG-003｜P2：测试运行状态不可核验

- `tests/test_v2_product_runtime_syslog.py` 覆盖大量 Product-like 状态、Raw、drain 和恢复断言，但本轮 `pytest` 不可用。
- `apps/desktop_electron/scripts/integer-runtime-syslog.test.mjs:89-90` 的 Windows 段在非 Windows 跳过。
- `apps/desktop_electron/tests/shutdown-failure-process.test.ts:12-13` 只在 Linux/macOS 运行 synthetic failure 段。

## 5. Windows 验收最小证据包

每次测试应保存：

1. Electron/Backend/Renderer Build ID 和 commit SHA；
2. 启动时 TCP/UDP listen address/port；
3. 正常 stop 前后 PID、线程、Socket、文件句柄；
4. `DRAINED`/`DRAIN_UNCONFIRMED`/`FINALIZATION_FAILED` 原始响应；
5. 异常退出后的残留检查和新进程 rebind 结果；
6. Raw receipt、Facts/Current/History 对账摘要。

缺一项，都不能将 Syslog Windows Product 验收标记为 PASS。
