# E05｜轨旁交换机接口：光模块历史时间窗的精确计数

**结论：保留现有产品默认实现。** 已验证同一输入上可以消除计数语句的一次临时排序，未验证完整 API 的 P95/P99 稳定改善。主线交付回归、可重复测量和结果记录；SQL 候选另存 `dot/nc-v2-e05-count-proposal`（`89c64af30cb81e42d2331d14f5c0c01847e2e550`），不含数据库迁移、索引、缓存、写入逻辑或发布切换。

## 测量的产品路径
- 实际 TEST `create_app` → `GET /api/device-management/devices/{uuid}/history?kind=optical&object_name=…&start_time=…&end_time=…` → `DeviceManagementWebService.get_device_history` → `DeviceFactRepository.count_object_history` 和 `list_object_history_page` → 原响应模型和完整 HTTP 正文。候选仅改带双边时间窗、类型为 optical 时的 COUNT，不改数据页。来源是交换机侧指定接口，不是 D01 的 FIT-AP 控制器侧，也不是两侧光衰联合投影。
- Renderer `getDeviceRecentChanges` 支持窗口参数；目前已核对的 `DeviceDetailPanel.vue` 点击入口走**无时间窗** Recent10，它不受候选影响。本轮不代表轨旁 AP 业务总表、首次采集刷新、写锁、现场或 Windows/Electron 的延迟。
- 合成库共 4,800 条接口历史，1,314,816 字节；固定目标接口的 1,200 条与其他接口、相同设备/接口但站点标签不同、其他设备的记录分开。涵盖规范接口名与缩写/边缘空白、NULL/0 值、独立业务时间/归档引用、等时时区偏移、空采集时间回退至变更时间、非法时间、次日边界。所有夹具由现有 Database 连接创建于临时 TEST 根，禁止 DNS、socket 连接及监听。
- 瞬时时窗精确返回 720 条，25 条/页；首/末页全部 HTTP 字段和顺序 SHA-256 分别为 `b072ae599d794d495f159df04f554dda8e21056174c19f496e0bf194e535b091`、`144290796eeb5bcd53acb5b8cf60396cf753699e9ba5a1ef26e44e7e0d7d848a`。跨日范围返回 960 条，39 页逐项 ID 对照独立夹具，所有原文按长度前缀顺序累积 SHA-256 为 `2d0a785a35edd791e1afc7a6b8d10e5f3339991c9fcfe16f39bff47f5647fd8d`，前后相同；空对象结果、错站 409、无窗口及仓储兼容别名 optical_module Recent10 另验。
- 单次稳态请求追踪到 3 个设备库连接（1 个现有常规、2 个只读）和 5 条业务读 SQL，其中两条是光模块历史计数与数据页。A/B 未减少连接和 SQL 数量，追踪不含连接初始化 PRAGMA。原 COUNT：索引按站点＋设备限定 → 临时 B-tree 排序 → 扫描中间结果；候选只保留原索引查找和相同筛选。SQLite 进度回调每 100 指令触发一次，计数 1,122 → 349 次（约减少 69%），数据页均为 445 次且保持原排序。**不是 69% 的端到端时间节省**。

## Linux 进程内 ASGI 性能
共享云机、多任务、非独占资源。每臂预热后顺序 100 次，计时含完整 HTTP 字节返回，不含测试端 SHA；P50/P95/P99 为近邻上秩；CPU 为整个进程；没有冷磁盘或并发压力承诺。旧/新为同输入默认/候选。

| 配对顺序 | Wall P50/P95/P99 ms，旧 → 新 | CPU P50/P95/P99 ms，旧 → 新 | 顺序请求/s，旧 → 新 |
|---|---|---|---|
| 旧1→新1 | 15.13/40.26/48.27 → 13.73/41.45/58.82 | 14.86/40.16/47.99 → 13.67/42.11/58.64 | 52.11 → 53.41 |
| 新2→旧2 | 14.89/44.34/55.77 → 14.93/58.34/70.94 | 14.64/43.96/55.94 → 14.75/58.16/70.86 | 54.25 → 44.45 |
| 旧3→新3 | 14.91/53.60/64.65 → 14.24/44.99/54.26 | 14.76/53.57/64.63 → 14.22/45.01/54.29 | 53.38 → 56.79 |

- 首轮用原位未改/候选代码；第二轮候选原位，旧臂从固定 Git 对象载入 COUNT 方法；第三轮两臂用同一加载方法且都先验证 39 页。各轮测量各自独立的单进程，内容摘要一致。两轮尾延迟不利，一轮有利，不把任何单轮当生产结论。
- 第三轮整体进程峰值 RSS 411,980 → 415,968 KiB，包含 Python/pytest、App 工厂、夹具、参考方法；不是单查询的独占内存或稳态增量。三轮每个臂的 `/proc/self/io` 物理读/写字节增量均 0，`rchar` 约 344 MB/100 请求（进程级读取字节，含缓存读取/测试开销，不等于物理磁盘流量）。未测锁等待；未观察或解释现场写库超时。完整数据见同名 results JSON。
- 重现：完整 Git 历史需同时含基线 `982fa3aa` 和上述提案对象；设置 `PYTHONPATH=<checkout>/src`。常规 `python -m pytest -q tests/test_v2e_switch_optical_window.py` 仅做确定性回归。Linux 基准设置 `NETCONSOLE_E05_BENCHMARK=1` 和 `NETCONSOLE_E05_ARM=baseline` / `candidate` 各运行 `python -m pytest -qs tests/test_v2e_switch_optical_window.py`。基准不访问远端。缺少提案对象则显式失败，不能把默认当候选。
- 建议下一步：在低配 Windows 用实际会发送范围参数的读取流程检查冷/热样本、锁竞争和完整用户操作尾延时后再决定是否启用。没有增加长期进程缓存，也无证据开展 Rust 重写。

专项 API 和既有 DeviceFactRepository 合计 **33 passed**；Ruff 通过，严格架构门禁 **12/12，0 豁免**。此前误用 SERVER 型 Linux 测试工厂，因内置 iperf 平台检查失败；改用实际 TEST 工厂，未跳过或修改产品平台检查。
