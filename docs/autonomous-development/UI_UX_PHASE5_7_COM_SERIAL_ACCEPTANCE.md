# Phase 5.7 COM 串口验收

状态：**PARTIAL**。

- pySerial loopback 与 Fake Serial 覆盖串口读取超时、关闭后的读写拒绝、写入异常、打开中途设备消失、读取时设备拔出、关闭后重新打开。
- 串口在 `open()` 抛错但端口对象已经创建时，现在会关闭该对象，避免遗留打开端口。
- COM 专项报告 `tests/test_terminal_serial.py` 8 项通过，Ruff、`py_compile`、`git diff --check` 通过。
- 设备参数默认值不变，仍为 9600 8N1、无流控。自动化 Fake/loopback 不能证明真实 USB 驱动行为。
- 当前机器枚举的 COM3/COM4 为蓝牙端口，没有确认可用的物理 USB 串口。
- 真实 USB 串口、拔插、驱动占用、波特率不匹配和设备端无提示符场景均为 `NOT VERIFIED`。
- 本轮没有连接真实设备或改变设备状态。
