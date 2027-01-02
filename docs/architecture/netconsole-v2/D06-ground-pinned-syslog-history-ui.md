# D06：现有地面无人值守回放页上的 V2 Syslog 证据

入口是既有「地面无人值守 → 归档回放 → 运行回放」，不是新的独立 Syslog 工作区、归档格式或跨源 History V2 大屏。只有产品在明确隔离 TEST、拒绝生产写入、禁用传统采集并登记局点绑定的 Syslog 读取能力时，`GET /execution-modes` 才返回 `v2_syslog_history_available:true`；无配置时不返回该字段。该字段只表示读取端口已登记，不证明已有可回读的解析结果。

当回放页和 Syslog 功能可用，界面先核对返回的局点 ID，只在明确能力成立时显示单条证据入口。用户选中后通过现有 `GET /api/rail-transit/ground-unattended/history` 发送 `projection=v2_syslog`、`data_type=syslog_parsed`、当前 `expected_site_id`、第一页一条读取。该入口不启动采集、不触发离线重放、不共享旧历史的运行范围、排序、过滤或分页。界面显示后端核验过的单条消息、接收时钟、运行标识及原应用载荷摘要；不推断设备身份、采样完整性或时钟修正。不支持时保持不可选，证据丢失或范围变化时取消请求、清除旧显示并不回落到旧历史。旧回放、旧 Syslog 及其筛选继续独立工作。

在恢复后的隔离工作环境重新验证以下命令，不能用故障前旧日志代替 exact HEAD：

- 后端：`PYTHONPATH=src python -m pytest -q tests/test_v2c_syslog_history_replay.py tests/test_v2c_ground_mode_api.py`
- Renderer：在 `apps/desktop_renderer`，`pnpm test src/views/rail-transit/GroundV2SyslogHistory.test.ts src/views/rail-transit/GroundExecutionModes.test.ts src/components/ground-unattended/GroundHistoryPlayback.test.ts`，以及 `pnpm exec vue-tsc -b`。

验证范围是实际产品 FastAPI 的隔离入口和挂载既有 Vue 回放页的组件测试。既有其他面板在 D06 定向用例中采用模拟，另跑原回放回归。没有浏览器、Electron 安装态、现场网络、正式库或实际设备验收。
