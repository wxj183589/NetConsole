# Ground Heartbeat Phase 2 Electron 验收

使用隔离源码 Electron Main、Preload、Renderer 和 FastAPI，数据根为 Workspace 下的 `test-data/NetConsole/ground-heartbeat-phase2-electron`，专用端口为 16922、16923、16924。已完成的回放 Run 使用隔离目录里真实采集的回环 Raw 和测试用运行索引。其余功能直接访问隔离 Backend。

1920×1080 与 2560×1440 为 Electron Renderer 视口，由 CDP 设置。当前源码以 4 个本机回环目标连续运行 3,601.944 秒，UI 切换 MR、回放、缩放和切页成功。停止后未留下探测子进程、监测请求、WebSocket 订阅或未捕获的 Renderer 异常。Electron 退出后 16922、16923、16924 均释放，重启后读到 19,378 条保留结果。

Renderer 内存稳定性 FAIL。第 0、10、20、30、40、50、60 分钟工作集为 345、520、543、597、585、613、648 MiB，JS Heap 从 63.5 MB 升至 151.2 MB。DOM 节点和监听器在最后一分钟低于首次采样，暂未定位内存增长的保留对象。原生导出 PARTIAL，系统保存对话框已打开，但自动化未找到文件名控件，未生成经核验的原生文件。两条历史 Run 可各自查询，连续切回仍有失败。证据位于 Workspace 的 `reports/tests/ground-heartbeat-phase2`。
