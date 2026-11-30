# Ground Heartbeat Phase 2 Electron 验收

使用隔离源码 Electron Main、Preload、Renderer 和 FastAPI，数据根为 Workspace 下的 `test-data/NetConsole/ground-heartbeat-phase2-electron`，专用端口为 16922、16923、16924。已完成的回放 Run 使用隔离目录里真实采集的回环 Raw 和测试用运行索引。其余功能直接访问隔离 Backend。

1920×1080 与 2560×1440 为 Electron Renderer 视口，由 CDP 设置。首次长稳记录截止第 12 分钟。当前源码整组重启后的新一轮从 06:35 开始，以原始记录中的单调耗时验收连续 60 分钟。证据位于 Workspace 的 `reports/tests/ground-heartbeat-phase2`。
