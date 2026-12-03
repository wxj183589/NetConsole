# UI Stage 4 日志验收

| 验证项 | 结果 | 证据 |
| --- | --- | --- |
| 实时事件来路 | PASS | 向隔离数据库写入唯一合成 marker。监听真实 `/ws/tasks` 帧确认相同 marker 到达，随后真实任务详情显示该日志。 |
| 任务切换与订阅 | PASS | Renderer 测试覆盖去重、取消订阅、切换后的迟到刷新与跨局点隔离。Electron 两个并存任务的日志隔离。 |
| 历史查询 | PASS | 325 条合成日志经实际 TaskRepository 持久化。使用游标向更早记录翻页，刷新深链接后回到同一任务的最新日志页。 |
| 日志上限和搜索 | PASS | 实时详情最多渲染尾部 300 条。历史最多 100 条/页。关键词高亮与切换后释放显示容器已验证。 |
| WebSocket 重连 | PASS | 在真实 Electron 关闭任务 WebSocket，观察旧连接关闭和新连接打开。新标记经重连后的真实 WebSocket 到达并展示。证据为 `live-reconnect.json`。 |
| 内存 | PARTIAL | 8 次打开/关闭中实时面板均加载 300 条并在关闭后移除。关闭后的 DOM 总节点稳定为 3237，GC 后 JS heap 从 34.55 MB 到 35.09 MB。未执行长时测试。证据为 `bounded-log-memory.json`。 |
| 日志导出 | NOT IMPLEMENTED | 独立任务日志提供复制。现有报告、任务结果和运行日志导出通过原产品入口。 |

WebSocket 承载现有任务事件。面板受任务和局点保护，由事件触发读取已持久化日志尾部，轮询作为断线回退。事件排序、脱敏、保留和持久化沿用业务事实源。

证据位于 `reports/tests/ui-stage4-task-center`，文件 `live-event.png`、`parallel.png`、`history.png`、`history-reload.png`、`bounded-log-tail.png` 和 `electron-results.json`。
