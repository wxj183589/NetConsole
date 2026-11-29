# Phase 5.6 Electron 生命周期

## 生命周期契约修复

PythonBackendManager 不再在健康 Backend 未 ACK 或未发出 shutdown complete 时强制结束子进程并报告 stopped。该状态现在令 stop 失败，保留子进程所有权，Electron 显示未完成清退和重试提示。收到 shutdown complete 后，如进程本身未退出，仍保留进程退出期限及终止升级路径。

Electron shutdown 失败后允许再次发起退出，避免 shutdown promise 永久锁定。组件 trace 进入结构化 Electron 日志。

## 验证

- Backend ack 超时、complete 超时、complete 后进程不退出、超时后重试均有 Backend Manager 测试覆盖。
- Electron 42 个测试文件、332 项通过。
- `pnpm run typecheck` 与 `pnpm run build:main` 通过。
- 隔离源码 Electron smoke 两次退出码 0。Backend complete 和 Electron complete 分别可在任务数据根日志中查到，耗时约 1.13 秒和 1.15 秒。
- 60 分钟隔离混合负载退出码 0，无所属孤儿进程，Backend 和 Electron complete 均被记录。

强退/Renderer 崩溃/Backend 崩溃/导出中退出/设备任务中退出等完整 Electron 故障注入矩阵没有在本轮全部执行，整体仍为 `PARTIAL`。
