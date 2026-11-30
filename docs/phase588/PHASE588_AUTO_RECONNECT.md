# Phase 5.8.8 AUTO RECONNECT

SSH/Telnet 复用会话 ID 与本地输出，退避重建远端 Shell。认证拒绝和主动断开会停止重连。新 Shell 只接受当前代次的输入。回环 SSH、Telnet 及其认证、队列和 Shell 初始化测试通过，源码 Electron 完成 Telnet 断线与无重放验收。
