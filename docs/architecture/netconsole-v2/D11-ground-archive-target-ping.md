# D11：历史分析页区分归档 Ping 目标

**入口**：「轨道交通 → 历史数据分析 → 地面无人值守 V2 → Ground 归档」。在时间选择器设定归档的实际时间段，输入归档中完整的目标 IP，按 Enter 或离开输入框。若只看某个 MR，再填写设备 UUID。清空 IP 恢复原有总览。此改动不改变默认数据源、Quick Ping、Heartbeat 会话或旧总览。

**解决的问题**：以前即使选择某个 MR，归档 Ping 仍会把同一时桶内不同地址的计数相加。现在查询在分组前按当前局点、目标地址及可选 MR 限制记录。相同 IP 可能复用；未选 MR 时读数是**该地址**的汇总，不代表唯一设备、列车或主备角色。目标按归档原文精确匹配，不解析 DNS，不发 Ping，不枚举现场设备。

- 已有 FastAPI 路由 `GET /api/rail-transit/ground-unattended/history-v2/archive` 接受可选 `target_ip`。Renderer 逐段传当前 `expected_site_id`，后端核对后只读打开快照；前端核对回传站点和地址。旧后端忽略参数、索引没有目标列、站点不符时不把总览当成该地址的证据。旧索引仍能读取总览。
- 在目标模式只读 Ping 汇总：丢包率按计数加权，最小／平均／最大 RTT 为时桶摘要，不是逐包原始帧或精确时标；缺失平均值保留空。没有匹配为无证据，不是离线。与目标未建立身份关系的设备事件、AC 和 MESH 状态不混入；不将窗口平移到其他有数据的日期。
- 按地址查询不读写响应缓存，每次经只读索引查询。旧总览的缓存及键不变，无新增缓存或索引。没有改采集、数据库 Schema、Raw 存储或写入路径。未宣称速度提升。
- 云端隔离验证：产品 FastAPI + 合成只读 SQLite，同一 MR/时桶的两个地址分别为 0% 和 100%，默认总览仍为 4/7；另测跨站/MR、空窗口、错输入、重复读取和归档字节保持。既有 24h/72h HTTP 指纹未变。挂载实际 Vue 历史页，以真实适配器和模拟 HTTP 返回检查进入、切换、拒绝旧端、清空恢复；未做浏览器绘图、Windows Electron 或现场验收。
- 复现：Python 运行 `tests/test_history_v2_archive.py` 和 `tests/test_v2e_ground_archive_http_profile.py`。Renderer 运行 `RailHistoryV2ArchiveTarget.test.ts`、`RailHistoryV2View.layout.test.ts`、`historyV2Archive.test.ts`、`historyV2Business.test.ts` 以及 `vue-tsc -b`。终端进程限制为隔离 TEST，禁用采集及正式写入。

**未覆盖**：主备双轨同时对照、同一观测的多源关联、按运行／设备更换区间切分、资产映射、全量质量分析工作台及 Windows 验收。这个切片不是 D 或 F 全阶段收口。
