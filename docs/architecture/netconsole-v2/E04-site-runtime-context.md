# E04 · 启动、切站后的局点上下文读取

**结论：正常 Registry 路径每次省一次全站元数据遍历。** 这不是“Windows 启动加速”或“整个切站加速”的结论。

| 真实产品链路 | 边界 |
|---|---|
| Renderer 的 refreshSiteContext → getActiveSiteRuntimeContext → GET /api/v1/sites/runtime-context → SiteApplicationService.get_runtime_context | 测量从 ASGI TestClient 发出 GET 到生成响应字节；使用产品 DesktopSessionMiddleware、路由、Service、路径和 JSON 读取。不是独立编造的处理函数。|
| Linux 单进程、9 个临时合成局点，稳定站号、配置文件、每站独立 site_meta.json | 无设备、套接字、现场数据或正式数据库。未启动 Electron、全产品生命周期或 Windows 工具。Desktop 全应用在本机 Linux 会遇到不支持的工具平台，不以替代组件宣称通过。|

以往，生成站表的 refresh 之后，revision 又 refresh 一次，并再读 Registry 字节计算 SHA。普通模式已存在 Registry 时，现在从**同一份字节**解析站表并生成 SHA；不会在请求之间缓存。物理目录仍按原规则验证，缺失 Registry 仍走旧的发现/登记路径，并在发布后计算修订号。稳定 active ID 仍独立按旧规则确认；不承诺 app-config、站目录、元数据及 Registry 跨文件原子快照。严格只读分支、局点切换写路径和独立调用 revision() 的语义不变。

| 9 站，100 次请求 | 基线 | 修改后 |
|---|---:|---:|
| 每次请求打开 Registry / site_meta（Python 文件打开审计，不是物理 IOPS） | 4 / 27 | 2 / 18 |
| 每次打开 SQLite 连接 | 0 | 0 |
| HTTP 实体大小 | 691 B | 691 B |
| 请求耗时 P50 / P95 / P99，ms | 3.979 / 15.033 / 21.007 | 3.861 / 6.328 / 7.703 |
| 进程 CPU P50 / P95 / P99，ms | 3.860 / 11.984 / 21.200 | 3.731 / 5.359 / 6.272 |
| 全进程峰值 RSS，KiB | 206700 | 206628 |

重复响应逐字节等同；两组均与独立构造的 9 站预期 JSON、原 Registry 路径的 SHA 对照。完整摘要在同名 JSON。文件打开计数为独立的一次采样；后续 100 次为热 OS 缓存、顺序请求、nearest-rank 分位数，每版本独立进程且非交错随机 A/B。共享机器负载不可控；时间尤其尾部、峰值 RSS **不用于性能晋级**。结论仅是确定性减少冗余工作，不推断总体启动/切站耗时、内存下降、SQLite 加速或图表速度。

**回归覆盖：**真实 SiteApplicationService.switch_site 的 A→B→A、并行 GET 服务读取一致、重复调用无缓存、受控原子替换期间站表与修订号一致、旧目录首次发现、坏/空 Registry 的普通路径兼容、严格只读路径拒绝且不写。单服务切换不包含完整产品 runtime rebind 或 Electron 渲染。

**复跑：**在兼容的 Linux Python 测试环境执行：`PYTHONPATH=src python scripts/dev/e04_site_context_profile.py --sites 9 --samples 100`。脚本只创建临时 TEST 根，自动清理。基线将同一探针放在独立 0867512f 工作树运行。补验由 Windows 上的同输入冷启动和真实产品 A→B→A 计时完成，另测数据库就绪和首帧，不能用此处结果替代。

本次结果：E04 新增参数化用例 7 项及既有局点兼容回归 4 项，共 11 passed；相关三份 Python 文件 Ruff 检查通过。
