# Phase 5.6 性能与资源记录

## 长稳采样摘要

长稳测试 3,600 秒，50 列车、100 MR、200 Heartbeat 目标，TCP/UDP 回环 Syslog。最终四阶段计数各 78,540，丢弃 0。UDP 发送 71,980，TCP 发送 6,560。数据、队列与完整性结果见 `UI_UX_PHASE5_6_GROUND_STABILITY.md` 和 Workspace 长稳 summary/metrics。

停止 trace 显示 ASGI task drain 约 0.30 秒，Heartbeat supervisor 约 3.52 秒，Uvicorn 总关停约 3.94 秒，Electron 总关停约 4.81 秒。新 bundle 上没有复现 30 秒超时。

本轮没有建立可比的历史版本 CPU/RSS 基线，也没有完成每分钟资源曲线、导出与回放叠加时的 P95 对比。CPU/RSS 与长期内存增长结论为 `NOT VERIFIED`。全量 Python 门耗时 1,672.67 秒，不能与产品运行性能混为一谈。

Renderer build 有 `::highlight` selector minifier 提示及 chunk size 提示，构建完成。未执行打包或发布构建。
