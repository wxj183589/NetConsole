# Phase 5.6 关停链路审计

## 历史故障证据

Phase 5.5 日志显示 Electron 向 Backend 发送 shutdown，收到 acknowledgement，等待 30 秒后超时并终止 Backend。日志没有 Backend shutdown complete，也没有组件级状态。因此只能定位到 Backend 清退阶段，无法从历史证据确定内部阻塞组件。

历史 Electron build identity 为 `c0e4dde5aeea6970237953d56b5cfe7a95281732`，早于 Phase 5.5 固定产品提交 `2fa73e2add049c36364f47469e0ae5c366e434fe`。本轮长测身份为 `ef4bae43298260e1ddb503a4edb2095c2cbe7d46`。这证明历史验收使用了陈旧 bundle，但不证明该差异足以解释所有超时现象。

## 代码风险

源码审计发现 Uvicorn 在 lifespan 退出前等待 connections/ASGI tasks；等待和多个线程池 shutdown 存在无统一总期限路径。Heartbeat/Ground worker 与 Deep Scheduler 也包含 join 或 executor 等待。没有组件 trace 前不能把其中任一项认定为根因。

## 本轮变更与观察

- Uvicorn 记录 listener close、connections、ASGI tasks 与完成状态，活动 drain 每秒输出资源计数。
- FastAPI lifespan 记录组件 request/start/completion 时间、耗时、task/worker 数和 failure reason。
- Electron Main 结构化记录组件 trace，并将失败状态展示到 shutdown 页。
- 未增加关停 timeout，未跳过队列或强杀正常 drain。
- 60 分钟混合运行的 ASGI task drain 约 0.30 秒，Heartbeat supervisor 约 3.52 秒，Uvicorn 总 shutdown 约 3.94 秒，Backend 完成信号正常；Electron 总关停约 4.81 秒。

结论为当前负载与新 bundle 下正常关停，原超时组件 `NOT VERIFIED`。下一轮应使用固定提交 bundle 对每类挂起组件做受控故障注入，保留 timeout 时的 trace。
