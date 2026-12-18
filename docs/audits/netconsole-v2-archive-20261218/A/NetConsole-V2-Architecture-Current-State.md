# NetConsole V2-A：从当前产品追到模块边界

基线：产品 main 的固定快照 `997037d270301037cef49354e115b9f97dfe5dd4`。只读；不代表分支以后不再变化。独立云端 8.6 快照 `b8ae8de960804b4803470a5e04c9ada31eda036c` **不是产品主线**。本文以产品代码为依据，没有把 8.6 上的合成/真实数据结论搬作 main 的验收结果。除一项明标的四行合成试验外，所有结果均是静态证据；不代表真机连通、现场数据、权限矩阵、生产库或 Windows 端到端结论。

## 从界面到业务

1. **桌面引导与渲染。** `apps/desktop_electron/src/main/index.ts:233,335,437` 涉及桌面启动、后端进程管理和主窗口；`apps/desktop_electron/src/preload/index.ts:5` 暴露受限桌面桥。Vue 路由在 `apps/desktop_renderer/src/router/{routes,index}.ts`，业务请求经 `apps/desktop_renderer/src/api/client.ts:250` 等由 Renderer 发到 HTTP API。不能把所有业务请求描述成 Electron IPC；前端菜单/路由可见性也不等于后端授权。
2. **服务组装。** `src/netconsole/backend/electron_runtime.py:199` 使用 FastAPI 应用工厂；`backend/api/main.py:1171,1638–1650` 组装 HTTP、WebSocket 和条件路由，`backend/api/router.py:46+` 负责按模块装配及部分功能门禁。终端会话、设备采集和只读回放分别核对，不能由一个 API 可达外推其它入口可用。
3. **History V2 的一个真实调用链。** `RailHistoryV2View.vue` 使用异步请求控制、导航器和图轨；`apps/desktop_renderer/src/adapters/historyV2.ts:235` → `/api/rail-transit/ground-unattended/history-v2/archive` → `src/netconsole/backend/api/ground_unattended_router.py:418–461`（局点、线程池、断连取消）→ `src/netconsole/services/ground_unattended/history_v2_archive.py:89–151,172`（显式归档目录中 index.sqlite，SQLite 只读且 immutable，query_only）。这是一条既有归档链；该代码不能单独证明 8.6 新 Bundle 重建库已能从该页面完整回放。
4. **通信质量。** `src/netconsole/services/mesh_quality_analysis.py:280` 有 MESH 质量报告；不能将已有分项指标视作“车辆 × 区段 × AP × 主备 × 多源”的完整质量模型。先固定相同输入和缺失语义，再做跨源对账。

## 四个影响下一步取舍的细节

| 产品主线所见 | 取舍及验收闸 |
|---|---|
| 轨旁交换机与 FIT-AP 在 `src/netconsole/services/rail_transit/trackside_optical_collection.py:834,856,861–864` 已可并行，且有逐设备持久化回调。交换机分支仍积累 futures/结果。 | 保留并行和连接限额，不重复做“从串行改并行”；改前先测低配机在长任务中的落盘延迟、缓冲与峰值 RSS。 |
| 同文件 `:760–786` 的 FIT-AP 结果回调记录持久化异常，但之后仍执行仅保留失败采集行的筛选。 | 用合成写入失败、重启、重试核对已取回行可重放，再决定确认点与释放顺序；不得称现场已丢数据。 |
| `src/netconsole/services/h3c_collect_service.py:1089–1090` 原始日志开关在该实现为真；`:409,481–482` 仍累积命令结果后批写。另一路 `src/netconsole/adapters/trackside_switch.py:449+,523–531` 收到文本后解析、写 UTF-8 制品，不能据此称有最初传输字节。 | 区分“开启原始日志”“何时持久化”“证据是字节还是已解码文本”；对已经完成的响应，单独验收掉电前的持久性与来源类型。 |
| 历史归档 `history_v2_archive.py:460–480,546+` 将非 online 状态降为 0；在四行隔离合成库中，**online=1、offline=0、unknown=0、NULL=0**，均标 aggregated，读取前后 DB SHA 相同。该模块还在缺乏 offset 时采用固定 +08:00 的既有约定。 | 确认离线、未知和 GAP 必须在返回、曲线和导出中区分；没有明确时区来源的旧数据不能沿用固定时区假设跨源排序。结果见 `projection-evidence.json`，不说明现场有多少行受影响。 |

## 附录及计数口径

- `module-mapping.tsv`：34 条决策。31 项现有业务域、2 项历史入口、1 项仍不完整的 V2 跨源模型。路径是“同域绑定证据”，不能当作所有行都是直接调用；对每项另列迁移策略和验收闸。KEEP 保留行为，REUSE 复用组件，REFACTOR 保留合同后可改边界，DEPRECATE 不恢复已退役入口；均不是批准删除。
- `feature-registry.tsv`：150 项字面注册。含内部/受限或默认不展示项目；不等于 150 个可用页面。`renderer-routes.tsv`：51 条子入口（含兼容重定向及展开的 4 个任务入口），不含容器路由。
- `api-handlers.tsv`：在后端 api 目录逐文件提取 757 条方法/相对路径装饰声明；包含条件挂载/开发路由，不能称为线上开放 757 个 API。服务导入/App State 列是相应 router 文件级信息，非每条 handler 均实际调用这些服务。
- `python-static-edges.tsv`：765 个模块中 3,341 条不同的包内静态 import 边；`python-static-scc.tsv`：11 个多模块强连通分量，最大 20 个模块。包含延迟/类型检查导入，不是运行时死锁，也不代表删除候选；动态引用和跨语言边界不能靠 import 穷举。
- `inventory.py` / `domains.py` 可在上述固定 SHA 相邻的 product checkout 重建清单；`check_projection.py` 只在临时合成库运行产品投影例程。以上均不写产品目录。
