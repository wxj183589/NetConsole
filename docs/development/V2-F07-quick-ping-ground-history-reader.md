# F07：在地面无人值守归档回放中读取一条已登记的快 Ping 样本

## 改动及实际入口

- 沿用 F06 的受信 TEST 装配、既有 OFFLINE_REPLAY 和 History 表。运行回放页仅在当前局点、快 Ping 功能和后端显式能力都匹配时展示入口；用户点击后，调用既有 `GET /api/rail-transit/ground-unattended/history`，指定 `projection=v2_quick_ping&data_type=quick_ping&expected_site_id=…&page=1&page_size=1`。无新路由、数据库结构、独立回放界面或新缓存。
- 原 Syslog 证据组件 `GroundV2SyslogHistory.vue` 重用为 `GroundV2PinnedHistory.vue`；在两个来源之间共享已有的能力发现、显式选择、取消和切站清屏逻辑。快 Ping 和 Syslog 不合并，历史总览不会自动读取新样本。没有受信装配则不宣告此能力。
- API 可附加精确 run_id、mr_id 和 mr_role。与登记值不符时，在访问 Raw 之前拒绝。不是历史范围或通用分页接口；不支持的过滤、未知查询项、无证据、缺失材料和内容不符均不改查旧索引，GET 也不补写或重新发布历史。
- 每次读取仅复核一条有限的原生输出、对应的回执与单记录封段标记，并核对 Catalog 和已存在的 History 事实；复用 F06 解析器从已证实的原文与采集时凭证重算，逐字段比较后才展示。数据库只读；最多并发两个证据读取。浏览器和服务端的成功响应均使用 no-store。旧默认查询和 D12 存储/缓存路径没有改动。

## 输出语义

记录 ID 包含 site、source、session、generation 和观测序号；原生 fping 序号另列，不代表链路状态。保留角色 PRIMARY/BACKUP、MR 标识、目标、原始输出及凭证摘要和 parser 版本。显示带偏移的主机读取时间，不补设备时间。原数据是 fping 合并进程输出，不是 ICMP 帧、历史 JSON 或整次采集证明。

|隔离输入|已发布 / 可见事实|页面|
|---|---:|---|
|PRIMARY，seq/RTT/size 均 0|1 / 1|0 ms，设备状态未知|
|BACKUP，seq=7，单次超时|1 / 1|超时，RTT 未知；非 OFFLINE|
|不可解析的诊断字节|0 / 0|409，没有可验证样本；不退回旧索引|

## 验证与限制

- 云端真实应用构造、FastAPI TestClient、真实工作器 + 模拟子进程、隔离 SQLite。使用三类样本，检查冷启动前后 idempotence、过滤拒绝、角色隔离、无回退、封段/事实损坏拒绝、GET 前后 History 文件 SHA-256 一致；无 projection 与显式 legacy 的响应字节一致。
- 相关 7 组 pytest：39 passed。归档回放页挂载既有 API 客户端的模拟传输验证：10 passed；包括明确选择、零值/超时、错站拒绝、取消和旧 Syslog 行为。Vue TypeScript 和原架构门禁独立检查。页面测试不是实际 Electron / Windows 验收。
- 仅覆盖单条已登记样本的已有产品读取路径。批量/整列车时间线、多源关联、设备通断推断、真实现场/Windows 和性能收益均未验收。没有重新读取两条线路原始数据，没有迁移或访问正式数据库。
