# W334｜Windows Product 增量验收审查

## 当前状态

**WAIT_ROG_IMPLEMENTATION**

当前主线：`9d2b3510358de1e63dd688dca97a763170a42bbb`。没有新增生产提交，也没有新的 Windows 执行证据进入本工作区。

## 待接收证据包

ROG 提供执行证据后，逐项核对：

1. 正式 Electron/Backend/Renderer Build ID、commit SHA 和数据根。
2. 四库初始化、重启冷读和身份一致性。
3. Product 入口采集及 Raw/Facts/Current/History 对账。
4. 正常停止、指定任务停止、全局停止和 drain 结果。
5. Backend/Electron 异常退出后的恢复和防重复派发。
6. TCP/UDP Socket、线程、进程、文件句柄释放与新进程重绑定。
7. Windows 原生窗口/DPI/GUI 证据（如纳入本轮验收）。

## 证据分层

| 证据 | 可证明 | 不能证明 |
| --- | --- | --- |
| CODE | 源码路径和控制流存在 | Product/Windows 执行成功 |
| AUTOMATION | 测试实际运行结果 | Windows 原生资源释放，除非测试确实在 Windows 执行 |
| PRODUCT | 正式入口调用链和运行结果 | 现场设备兼容性 |
| WINDOWS | 目标 OS 上的启动、持久化、释放和恢复 | 真实现场，除非使用核证设备/Golden 数据 |
| FIELD/GOLDEN | 现场或核证数据行为 | 未覆盖的其他场景 |

未收到原始日志、命令、环境信息和结果文件前，不标记 PASS/VERIFIED；不把 Linux 或 synthetic test 替代 Windows 验收。

## 当前结论

W334 保持 `WAIT_ROG_IMPLEMENTATION`。本轮不自行打包、运行长稳测试或修改生产代码。
