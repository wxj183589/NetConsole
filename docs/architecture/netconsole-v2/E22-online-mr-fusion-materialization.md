# E22 / D28 后续：Online MR Fusion 中间物化候选

**结论：仅接纳证据，候选不启用。** 单个局部阶段的 Python 分配峰值显著下降，但小样和中样整链都无法证明稳定获益，中样进程 RSS 未下降。不是纯采集长期占用、Windows 或 T05 的验证结果。

基线：`14476e780968e0150a156d1a66e2f7a0c0bf19f8`。独立候选/复跑脚本：`53fe9166f4c4725dc8ceae73b35266a0ac7b3ae1`；边界与故障测试：`bbf256cf0fe425f6e4f093b19baee9b94f8e186e`。独立本地 ref `dot/nc-v2-e22-online-mr-fusion-candidate`，主线只采用报告。

## 观察入口与改动

真实 `POST /api/online-mr/sessions/{id}/parse` → 既有注册任务 `online_mr_parse` → 原 Raw 读取/解析/身份投影 → 候选 SQLite 内 `OnlineMrTimelineFusionService.rebuild` → 原子发布 → 原任务详情及业务摘要、主链路、链路明细、时间线、RSSI 和原始尾部读回。使用真实 TEST FastAPI、任务仓储和注册处理器；测试启动适配器在进程内执行处理器，不是原生 Windows/Electron 或实际子进程性能。

之前并存 SQLite 全行列表、完整逐行字典、逐样本组和完整样本 DTO 列表。候选保留同一个原顺序 SQL，使用带上下文的游标遍历，组内只保留 ACTIVE 所需的 peer / RSSI、保留非 ACTIVE 组存在性；完全读完并关游标/连接后，按原有 Python `str(collector_time), int(radio or 1)` 序构造给段融合阶段使用的样本。未改变同键行顺序、段身份/ID、端点、RSSI NULL/0、原有分组标签、SQLite 窗口聚合/回退、解析器/业务 API、数据原件、D28 默认、D31 指纹或 D33 时间来源。

仍会持有每个规范化键的一组 ACTIVE 值、排序时的键/引用、分段列表及现有 RSSI 累加输入；此前其他模块的物化也不变。不是整链有界，不消除历史时隙缺失，不为未知段补时间或身份。每个原聚合和整批回退继续照常执行；探针中样有 5,665 条 SELECT（一次明细读取＋原每段六次），不代表扫描行数或锁耗时。此基准不单独生成 Ping/IPerf/Busy 源，范围聚合一般为空；非空 Ping/Busy 与旧回退语义另有定向数据覆盖。

## 同输入、同业务输出

Linux x86-64、CPython 3.13.5、云端共享机。两批各只生成**单个** MESH 原始文件（而不是海量独立文件），最大的 2,922,017 B，低于 18 MiB。每臂使用独立短时 TEST 路径和真实候选库，无另建数据库克隆。旧臂用 Git 固定提交加载**原**仓储及诊断解析器；两臂固定相同的业务/任务时钟、UUID、文件 mtime 和 Worker 回包计时字段。真实计时由外层 clock 单独取得。核对原始字节 SHA、完整 SQLite 逻辑 dump（所有字段、ID、指标、元数据）、11 个实际 HTTP 结果（含 POST 与任务状态）、完整注册 Worker 返回及进度；没有剔除 DTO 字段。

| 批次 | 文件与事实 | 段数（ACTIVE / MULTI_ACTIVE / NO_ACTIVE） | 业务与 SQL |
| --- | --- | --- | --- |
| 小 | 24 块 / 58,439 B / 288 条 | 19（9 / 3 / 7） | 原始、HTTP/Worker、完整 SQLite 与探针的 154 条 SQL 顺序摘要一致 |
| 中 | 1,200 块 / 2,922,017 B / 14,400 条 | 944（525 / 122 / 297） | 原始、HTTP/Worker、完整 SQLite 与探针的 7,554 条 SQL 顺序摘要一致 |

小批原始 SHA `3a7ccc810bd6dc10fa812fa6f3f1491ec7309118223f17166bd0dfb0f51480e5`，SQLite `7f82625bd6d5a850cdefd45d8b18d35559c8cd12f81c2b706523758efea448be`，HTTP/Worker `ccc5f0a5b3204187f33e34f5c5a3459601b0a21087c2fb42a800dda4288c2360`。中批原始 `b7ceae919b5abd9baae21356c3e705c0ac7702b79e6e5d30218d06177fcd3149`，SQLite `1e632594fe705e93e3dc0cd7ba584faf2c389b0fc1f84e77c710a4e44630fd51`，HTTP/Worker `4e19cb1d84b3633b02667c0d245b9dba253caff1ee084cf1eda43746eff11b83`。完整结果与 SQL SHA 见配套 JSON。

## 局部收益和未观察到的收益

每批做一对显式 tracemalloc + SQLite 回调，以及不带这些探针的 ABBA（每臂 n=2）。SQL 回调只维护计数与流式摘要，**不**保留 SQL 列表；计数不涵盖回调拆除后的事务 COMMIT，不是 I/O 计数。内存是从 Fusion 开始到结束的 **Python 被跟踪分配峰值**，不是阶段 RSS 或进程 RSS。

| 批次 | 局部跟踪峰值 B（旧→候选） | 无探针 Fusion 墙钟中位（旧→候选） | 无探针整链墙钟中位（旧→候选） |
| --- | ---: | ---: | ---: |
| 24 块 | 183,544 → 29,438 | 2.85 → 2.69 ms | 540.29 → 518.84 ms |
| 1,200 块 | 9,286,330 → 919,323（−90.1%） | 38.50 → 33.02 ms | 4,270.27 → 4,308.99 ms |

中样两个配对的整链变化方向相反、进程 RSS 约 277–278 千 KiB，无改善；小样整链波动也不能归因给局部工作，中样无探针 Worker 仍 3,917→3,952 ms。因此不发布端到端提速、任何尾时延百分位、低配/Windows 外推结果，也不改生产默认。代码口径 493,278→493,271（−7 行）仅在独立候选；仅合报告时生产行数不变。

## 兼容验证、运行边界

- E22 定向 5 个，包含定向的扩展 Python 97 个，全通过；Ruff 和架构门禁 12/12。未修改 Renderer 或声称 Windows/Electron 通过。
- 定向覆盖同秒多个不同 peer、缺 radio / 0 / 负 radio、NULL 与文本时间映射到同键、同组源行顺序、跨会话排除、UNKNOWN 保持旧 NO_ACTIVE 分组及近毫秒半开段窗口。零 RSSI、NULL、Ping 相邻端点、既有 Busy 全表退回语义和原业务 segment ID 仍保持。
- 真 SQLite VM interrupt 在游标迭代中报错；另测注入读中取消和既有任务检查点的取消。前者与注入故障均显式证明游标/连接关闭；所有故障都保留前版已发布 SQLite 及原始字节、清除未发布候选。未新增中途轮询，也不承诺原来不检查取消的 Fusion 时段会立刻停。
- 只用云端合成测试，未接现场、外网、Windows、本地机、真实档案或正式数据库。中途执行传输曾断开，最终结果取重连后完整持久记录；未推断断开原因。此次原生子智能体未暴露可独立核验的模型和档位，不猜测。
- 复跑：在候选本地 ref，使用受管 Python、`NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 NETCONSOLE_COLLECTION_MODE=disabled` 及显式隔离 `NETCONSOLE_DATA_ROOT`，运行 `python scripts/dev/benchmark_e22_online_mr_fusion.py --arm original --blocks 1200 --profile`，改 `--arm candidate` 为另一臂，不带 `--profile` 得辅助墙钟。另用 `--blocks 24` 跑小批。原臂只读取固定基线 Git 对象，无网络。
