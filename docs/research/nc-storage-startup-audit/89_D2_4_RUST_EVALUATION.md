# D2.4｜Rust / 新技术评估

结论：`DEFER`，当前不需要 Rust。

本轮最大收益来自职责收窄和查询投影：Heartbeat 身份增强从约 1,047.64 ms 降至 11.91 ms，AC APS 上下文阶段从约 302.88 ms 降至 104.95 ms。这些瓶颈不是 Python 原始解析吞吐的证据。

当前没有完成 Rust、Arrow、列式存储或 Sidecar 的端到端基准；`rustc/cargo` 也不是本轮可用的必要依赖。只有在 SQLite/读取分段、Renderer 和候选索引均不能满足真实 P95，且有固定输入、输出逐条对账、部署和取消语义后，才值得做窄范围 PoC。
