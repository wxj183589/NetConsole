# C16：有限纯采集产品链，Linux 云端基线

在 `d23c1db67794a9cf3b6e13d42bf036a02b161181` 比较开启产品封段与仅持久化的相同有限任务。真实 FastAPI `POST /api/rail-transit/ground-unattended/start` 经 GroundV2Wiring 调用现有采集引擎、资源探针及 FileReceiptSink，含原始文件与回执的原子发布和 fsync。没有运行实际 fping，没有使用业务库和现场数据；输入是同一 PRIMARY 来源的两条合成进程输出，不是 ICMP 传输帧。

| 情景 | P50 / P95 / P99 | 任务/s | 记录/s | 本轮 CPU（用户态＋内核态） | 至计时结束进程峰值 RSS | Raw 文件占用 |
|---|---:|---:|---:|---:|---:|---:|
| 不封段 | 11.534 / 21.297 / 106.192 ms | 72.550 | 145.100 | 1.058 s | 290,968 KiB | 2,560,000 B |
| 产品自动封段 | 13.516 / 18.307 / 72.421 ms | 64.976 | 129.952 | 1.145 s | 284,128 KiB | 3,072,000 B |

每个情景在独立测试进程串行运行 120 个计时任务，前 5 个预热任务不计时。每个任务独立代次，实际产品资源探针参与。进程峰值 RSS 含依赖、FastAPI 和进程内 HTTP 客户端；占用是文件实际分配块，含预热、不含目录元数据。Factory/Lifespan 本身另计 1.961 s、1.899 s，不计入任务时间。两次运行的尾延迟不能用来断言封段更快；C00 只读 API 并不是这条写入链的优化前基线。

每种情景回读 240 条计时观察、11,760 字节；语义和内容签名一致：`6e3b7cd9424caaff8a66fb3632ca6e1003a5ad9f2b43c3647746dd51d7aeb69b`。封段情景的 120 个封段全部重新校验；解析与投影计数均为 0。输入、输出字段与 SHA 校验不计入 HTTP 延迟。没有做高负载、真实网络、冷盘、后台任务轮询或 Windows 性能验收。

复现：在云端源码仓依赖环境中，设置 `PYTHONPATH=src NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0`。分别运行 `python scripts/dev/benchmark_v2_collect_only_product.py` 和同一命令追加 `--seal`；脚本自建并清理隔离作业目录。结构化脱敏输出见 [JSON 基准](v2-c16-collect-only-cloud-baseline.json)。
