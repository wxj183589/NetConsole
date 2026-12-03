# Stage 4.2.1 最终验收

Stage 4.2.1 以 `c4345eeae9cfff7e060e25cde2a98a62e08b2c29` 为产品基线，版本 1.5.21。最终门禁、回归、实机与 Git 证据见 Workspace 的 `reports/tests/ui-stage421-config-stability`。

验收状态为 **PARTIAL**。S6850 实际下发、回执丢失回滚、真实 Worker 写入后中断恢复和同设备互斥通过。原生 Electron 双窗口切换、刷新及关闭标准输出后的启动通过。不同设备的并发调度用隔离适配器验证，真实多交换机并发为 NOT AVAILABLE。

上一候选提交的两次全量门禁均因 Python Syslog 用例失败而未通过，两次 Package Smoke 均通过。此次补充修复 Ground Syslog 临时端口在 TCP 上冲突时重新选端口的问题。SQLite 投影故障注入显式等待原始记录可读边界，保留全部恢复数量断言。Quick Ping、配置恢复和 Syslog 定向检查共 49 项通过。按用户要求，最终提交的三轮 Functional Full Gate 标记为 NOT RUN。

- [Quick Ping](STAGE421_QUICKPING_FIX.md)
- [Worker 恢复](STAGE421_WORKER_RECOVERY.md)
- [配置回滚](STAGE421_CONFIG_ROLLBACK_REGRESSION.md)
- [设备并发](STAGE421_DEVICE_CONCURRENCY.md)
- [原生 Electron](STAGE421_MULTISITE_ELECTRON.md)
- [模板状态](STAGE421_TEMPLATE_STATE_FIX.md)
