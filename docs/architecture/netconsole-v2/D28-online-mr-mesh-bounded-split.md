# D28 / T05：Online MR MESH 原始日志分块内存

**结论：独立候选通过合成数据验证；不进入产品默认路径，T05 未关闭。**
固定基线 `15bd8365f60bcc0457b045bd8887e2aa6a02eaf4`；独立候选 `496cab024229f6758e9f4687ccbdf779a7fab0b1`。主线只接纳证据报告，不改变原采集、解析、存储或发布行为。

## 改动范围和旧契约

- 实际入口：`OnlineMrAnalysisView.vue` → `railTransitWeb.parseOnlineMrSession` → `POST /api/online-mr/sessions/{session_id}/parse` → `RailTransitWebApplicationService.start_online_mr_parse` → 注册任务 `online_mr_parse` → `_online_mr_parse` → `OnlineMrParsedDatabaseUpgradeService.rebuild` → `OnlineMrDiagnosisParser._parse_mesh`。原实现一次读取、解码、清理全文件，并聚集全部头匹配/文本行及块对象；直到全部分块完成才投影。
- 候选仅改这条 MESH 入口。固定读取块 128 KiB，先在同一描述符上确认候选编码、全文件旧头/RX 格式优先级和输入 SHA-256，再回到开头，逐块交原业务解析器。严格全文件解码顺序仍为有 BOM 的 UTF-8-SIG、UTF-8、GB18030、GBK，全部失败才 UTF-8 替换。全文件只要有一个有效形状的旧 `>>>` 头，忽略 RX 分块。时间戳仍沿用旧匹配/解析，不发明时钟或来源。
- 文本处理仍先移除所有 U+FEFF，再做 CRLF/CR→LF。旧头和 RX 的行边界差异保留，文本偏移是**归一化后的字符位置（半开区间）**，不是原始编码字节位置。保持同次序、末块、无换行尾部、空块及 RX 时钟/主命令切分；兼容 `split` 入口仍可用，不把 `SessionAdapter` 或其他采集文件改成此流读取。
- 原文件只读，不增加业务缓存、临时副本、数据库架构或迁移。读取期间检查取消；检查同一描述符的前后文件标识、源路径最终文件标识和两次成功读的 SHA，发现变化不发布该候选库，保留旧库。检查不是冻结或锁定来源的保证。
- 有界指不再按全文件的独立块数累积内存，实际工作集仍随最大单行/单块增长，超大无头/无换行行和单个巨大块没有绝对 RSS 上限，不会为了内存剪掉业务内容。SQLite 写入、身份重映射、TimelineFusion 的全主链路加载/分组和任务末尾身份 shadow 的事实物化仍是独立阶段，未建立整链内存上界。

## 分块阶段的实测

Linux x86-64（AMD EPYC 9V45；CPython 3.13.5），云端共享环境；单进程每次生成一个合成文件，读入前先取输入 SHA；没有现场文件、库、套接字或工具安装。两臂都计算所有块六字段的顺序摘要，QA 摘要在计时内；输入文件非冷盘。RSS 是 Linux 进程整个生命周期高水位（已含解释器及导入成本），不是某对象大小，也不是 Windows / Electron 或真实产品整链峰值。

| 合成输入 | 块数 | 独立样本/臂 | 旧 / 流 RSS 高水位（KiB） | 旧 / 流墙钟（ms，样本值） |
| --- | ---: | ---: | --- | --- |
| 旧头 UTF-8，9,999 行 / 741,590 B | 3,333 | 2 | 46,516、43,032 / 40,196、40,308 | 29.063、16.362 / 17.184、17.869 |
| 旧头 UTF-8，99,999 行 / 7,416,590 B | 33,333 | 2 | 80,828、80,804 / 40,448、40,472 | 504.066、225.255 / 170.632、234.032 |
| RX GB18030，99,999 行 / 10,449,893 B | 33,333 | 2 | 100,652、100,692 / 40,648、40,256 | 501.753、408.770 / 474.568、410.344 |
| 旧头 UTF-8，999,999 行 / 74,166,590 B | 333,333 | 1 | 460,636 / 40,468 | 2,776.514 / 1,657.173 |

前三组执行顺序为旧、流、流、旧；最后一组每臂只运行一次，没有建立百万行 SQLite 库。每组同字节和完整块 SHA 完全一致，具体 SHA 与 CPU 样本见 JSON。结果支持**分块阶段**的内存占用不再随块数线性增长；计时受共享负载影响，不能发布 P95/P99、现场提速或 58 GB 问题已解决的结论。

## 实际 API、注册 Worker、失败回退

小样本 6 块旧头 UTF-8、中样本 240 块 RX GB18030。通过真正的 FastAPI 路由提交 202，并调用实际 Job Registry 中的处理函数、重建服务、影子 SQLite、身份诊断和产品查询；只用适配器代替启动独立子进程，未运行 Windows 启动器、Electron 或设备。两臂分别在隔离根写入同字节合成档案，固定同一会话、任务/测试时钟、文件 mtime 和计时输入，原始响应及 SQLite 逻辑 dump 未剔除字段。另将固定基线的原模块独立导入，保持同一结果。

- 比较范围：解析请求 202、七个会话读接口 200（详情、原始摘要、原始尾部、业务摘要、RSSI、时间线首页和越尾页）、实际任务详情 200 / COMPLETED、Worker 完整返回值和全 progress、SQLite schema/所有业务及元数据行、输入 SHA-256。完整摘要（旧/流分别一致）：旧头 6 块 `bff62efd31e296e8be47198dbe1d50507714c95223e7366fc75b6b3f4c4ed830`；RX 240 块 `374f4465ab9cf82e1594ca8e8b883707e6e8a2af75743910bb81352badf7fc3b`。不宣称 SQLite 整个容器按字节相同。
- **既有 HTTP 缺陷，未计为应用通过：** 成功重建数据库后，`GET /api/online-mr/sessions/{session_id}/database-summary` 在同一受管 FastAPI 环境下两臂及原基线都返回 HTTP 500。路由声明 `ApiResponse[dict[str, object]]`，实际 `data` 是 `OnlineMrDatabaseSummaryDTO(status=ready)`；错误是 FastAPI 响应校验在 `response.data` 要求字典（`dict_type: Input should be a valid dictionary`）。该问题不是分块引入；本阶段不修该调用契约。
- 44 个定向测试：1、2、5、31 字节及 128 KiB 读块、编码回退、独立 CR、跨块 BOM/CRLF、GB18030 四字节、UTF-8 替换、空文件、无头尾部、RX/旧头混杂、字符偏移和权限重试；候选写中取消、末尾坏日期、模拟写异常、读取中追加、同字节/同大小/同 mtime 的路径替换都保原已发布数据库，清除候选并持久化 `FAILED`。故障测试中的追加/替换由测试写入者模拟，不是候选修改原始档案。
- 另外 209 个 Python 回归通过；2 个原样失败在原基线复现，均在默认 Windows-only fping/iperf3 路径解析阶段被 Linux 拒绝（不是候选、不是现场）。Vue 5 文件 / 60 测试通过；架构门禁 12/12；Ruff、Git 差异检查通过。
- 仍未启用原因：Windows 上新版读句柄延长至逐批业务写，可能改变文件轮替行为；并发追加/替换更早拒绝，晚出现坏日期也可能在发现前写进隔离候选，旧模式会先识别全部分块才写。现有验证只证明真实已发布旧库在测试故障下保留，不证明所有旧异常顺序、Windows 文件共享/替换或现场持续运行行为完全等价。

## 复跑与恢复

在**独立候选提交**并已配置受管 Python 依赖的云端 TEST 工作根执行。无需设备、正式库或真实档案；脚本只自建后回收一个临时文件：

```bash
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0
export NETCONSOLE_COLLECTION_MODE=disabled PYTHONPATH="$PWD/src:$PWD"
# NETCONSOLE_DATA_ROOT 指向已隔离的 TEST 数据根
python -m pytest -q -s tests/test_d28_online_mr_streaming.py
for mode in old stream stream old; do
  python scripts/dev/benchmark_d28_online_mr_split.py --mode "$mode" --wire legacy --encoding utf-8 --lines 99999
  python scripts/dev/benchmark_d28_online_mr_split.py --mode "$mode" --wire rx --encoding gb18030 --lines 99999
done
# 可选单一约 71 MiB 文件，仅分块，不建库
for mode in old stream; do
  python scripts/dev/benchmark_d28_online_mr_split.py --mode "$mode" --wire legacy --encoding utf-8 --lines 999999
done
python scripts/architecture/run_all.py
```

候选产品口径 492,600→492,728 行（+128）；主线只接报告，产品行数净值 0。实现未迁移 Windows、无发布/打包，不连接现场、Windows 工作站或生产数据库，未访问两条线路的原始数据。当前子智能体运行未提供可核验的模型及推理档位标识，不猜测档位，也不宣称后台持久运行。
