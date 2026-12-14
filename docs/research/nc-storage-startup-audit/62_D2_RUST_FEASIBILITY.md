# 62｜D2 Rust 可行性评估

状态：`PARTIAL / DEFER`

## 环境事实

本轮未发现 `rustc`、`cargo` 或 `duckdb` 可执行文件；Python 环境也没有 `pyarrow`、`duckdb`，只有 `numpy`。按任务边界没有全局安装、修改 PATH 或引入新系统依赖，因此没有 Rust PoC 对照表，不能把“预计更快”写成实测结论。

## 候选边界

适合未来做 Rust PoC 的窄边界：

- AC/MESH Raw 的流式读取与结构化解析；
- 大文件过滤、时间排序、分组聚合和 First/Min/Max/Last 降采样；
- Counter 增量计算；
- 通过 Arrow IPC 或紧凑批量 DTO 把结果交给 Python。

暂不适合 Rust 化：Electron/Vue、公共 UI、路由、普通 CRUD、设备管理和已经稳定的 Python 业务编排。Argus 采用 Rust + GPUI 的原生 Windows 任务管理器架构，但 NC 当前明确继续 Electron + Vue + ECharts；只复制数据层和刷新策略，不复制桌面框架。

## 当前证据下的判断

本机 Python Parser 对 4,393 个真实 Raw 文件的全量结果为 15.243 秒，吞吐约 131,091 Link/秒；同时 Online-MR 末尾 Snapshot 的 SQL 查询约 275.5 ms，按 Session 页约 315 ms。现有证据更像是“读取/索引/分段查询结构问题”，尚未证明 Python 解析是端到端主瓶颈。因此当前决策为：

| 决策 | 结论 |
| --- | --- |
| Rust 立即进入生产链路 | `DEFER` |
| Rust 只读解析 PoC | `NEEDS EVIDENCE`，需先固定字段语义和样本清单 |
| PyO3 | 候选 A；部署简单但 ABI/打包耦合更强 |
| 独立 Sidecar + Arrow IPC | 候选 B；隔离更好但需进程管理和传输预算 |
| 引入门槛 | 同语义下 CPU 处理至少 2 倍，或端到端 P95 改善至少 30%，或峰值内存下降至少 30%，且部署复杂度可接受 |

## 下一步 PoC 条件

在具备受控 Rust 工具链后，使用相同的 4,393 Raw 文件和固定输出规范，对比解析耗时、吞吐、CPU、峰值 RSS、P50/P95、取消响应和输出大小；必须逐 Snapshot 对账 `ac_time`、Link 数量、状态、RSSI、MAC 和空值语义。若只提升单纯 Parser 而页面仍受全表扫描或 Renderer 阻塞，不能据此引入 Rust。
