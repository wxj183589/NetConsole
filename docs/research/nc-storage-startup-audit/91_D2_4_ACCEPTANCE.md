# D2.4｜最终验收回答

1. Heartbeat 1283 ms 的真正瓶颈是 AC 身份增强路径物化过宽的 Link/AP 投影，profile 中为约 1,047.64 ms。
2. HZL10 Heartbeat API 约 1,152 ms 降至约 101 ms，profile 总耗时 1,144.16 ms 降至 91.99 ms，`PASS`。
3. AC APS 560 ms 的主要耗时是列表不必要的完整交换机上下文/详情查询，约 302.88 ms。
4. APS 优化后约 356 ms API、上下文阶段约 104.95 ms，`PASS`。
5. HZL10 Link 的历史冷读仍存在宽查询/全表扫描瓶颈；本轮没有改正式索引。
6. 候选索引没有在本轮真实执行，状态 `NOT RUN`；定向 AP 投影优化有真实收益。
7. Electron 同进程 A→B→A 未通过，状态 `BLOCKED / NOT VERIFIED`，因为真实根只读启动不允许持久化激活。
8. 30 秒连续滚动 FPS：`NOT RUN`。
9. 图表 API 已接入真实 History V2 归档，24 h 查询约 1.20 s；Renderer 可视化完整交互：`NOT VERIFIED`。
10. History V2 已展示层可读取真实归档数据（API `PASS`），不把此结论扩大为截图级 UI 验收。
11. 旧 MESH 非空 Session 回放：`BLOCKED / NOT VERIFIED`。
12. 公共查询层的投影、Site/source 缓存隔离和 History 路由有合理改进；公共组件实测长滚动仍未完成。
13. CPU/RSS：`NOT RUN`；不能宣称已改善。
14. Rust：当前不必要，`DEFER`。
15. 实际瓶颈：History V2 大范围扫描、正式 Link 查询索引、同进程安全切换、Renderer 长列表/FPS、旧 MESH 非空样本。

总体状态：`PARTIAL`。数据安全：`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`、`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN`；canonical DB 未被本轮观察改写，但 B-009 的 WAL/SHM 来源未归因。按任务要求：`COMMIT=NOT RUN`、`PUSH=NOT RUN`。
