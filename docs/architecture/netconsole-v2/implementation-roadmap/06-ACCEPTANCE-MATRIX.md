# 06 验收矩阵（可执行标准与证据等级）

## 1. 本轮已实测结果（如实登记，不升级状态）

环境：Linux 沙箱、Python 3.11.2（项目要求 ≥3.13）、Node 22。**以下结果不构成
任何 Windows/真机验收证据。**

| 套件 | 结果 | 说明 |
|---|---|---|
| `test_ground_unattended_syslog_field_validation.py` | 33 passed + 1 failed；`TZ=Asia/Shanghai` 复跑失败例 passed | 失败例根因：`device_time` 用机器本地时区（`syslog_runtime.py:4156`）。登记为 D04（规范已定）实施输入 |
| `test_v2_integer_foundation.py` + `test_v2_integer_catalog.py` | 43 passed | 整数地基/目录（DAT-01/07）Linux 可信 |
| `test_v2_collection_engine.py`、`test_v2_collection_file_raw.py`、`test_v2_collection_resource_probe.py`、`test_v2_collection_resources.py`、`test_trackside_ap_business_statistics.py`、`test_trackside_ap_business_snapshot.py` | 80 passed | COL-01/02/11、BIZ-03 Linux 可信 |
| Renderer 定向 4 文件（RSSI/图表/QuickPing/Syslog locale） | 29 passed | NC-FIELD-020/021/026/027 展示层 |
| 未运行 | 全量 pytest、Electron GUI、安装包、真机、长稳 | Python 3.11 无法收集 PEP695 文件；Windows 专属套件在 Linux 为假失败（上轮已定性） |

证据等级：**A** 本机代码+实测（上表）；**B** 代码核实、未复跑；**C** 仓库文档登记
（矩阵/C15/台账/切片文档，未独立复现）；**D** 需 Windows/真机新证据。
任务状态升级规则：`TEST_ONLY→PARTIAL` 需正式入口集成测试（A/B 级）；
`PARTIAL→DONE` 需对应环境层验收单（Windows 真机/低配/长稳按任务注明）；
任何等级不得跨环境冒充（Linux 通过≠Windows 通过，合成≠现场）。

## 2. 通用门禁（每任务合并前必过，来自 `docs/testing/BASELINE.md`）

```powershell
# FAST（开发内环）
<python> -m pytest <定向文件> -q
pnpm --filter <renderer> exec vitest run <定向文件>
pnpm --filter <electron> test        # Electron 改动时
ruff check <改动范围> ; git diff --check
# CONSUMER（L3，合并候选）
<python> -m scripts.quality.local_gate --mode consumer
<python> -m scripts.quality.check_change_impact --base-sha <base> --head-sha <head>
# FULL（L4/发布基线，真机环境执行）
<python> -m scripts.quality.local_gate --mode full
```
数据隔离铁律：`RuntimeMode.TEST` + 唯一 `test-data/NetConsole/_runs/<task>/<run>`；
禁止读/写 `D:/NetConsoleData` 与正式库；子进程须显式 `PYTHONPATH=src`（基线原文）。
量化门槛一律用规范 §25.3 原值（不降标）：低配启动 ≤5s、基础切站 ≤2s、
历史视口 P95 ≤500ms、原始落地 P95 ≤250ms、低配图表 ≥30FPS/标准 ≥60FPS、
已确认数据丢失=0、重复导入重复观测=0、跨站污染=0、停止后遗留连接=0、长时内存不无界增长。

## 3. 逐任务验收表

| 任务 | 环境层 | 关键命令/方法 | 量化/明确门槛 | 证据须含 |
|---|---|---|---|---|
| T00 基线同步 | Linux/Win 代码层 | `git merge-base`/远程差异 diff 复核（快照数见 01 §5：第三轮 18 文件、第四轮 28 文件，启动时重新 fetch 为准）；同步后重跑 §1 两套件 | 与本地差异逐文件关闭或登记；两套件结果不低于 §1 基线（43/80） | 同步清单+复跑日志 |
| T01 决策冻结 | 文档评审 | 08 文档 D01~D12 逐项签收 | 每项有结论或延期降级方式；无空项 | 签收记录 |
| T02 四域契约 | 集成（隔离） | `pytest test_v2_integer_foundation/test_v2_batch_journal/test_v2_collection_engine -q` | 四库跨域引用完整性 0 违例；同包重放新增=0；契约版本递增并过 B01 检查 | Schema diff+回滚演练记录 |
| T03 整数正式入口 | Windows 正式环境 | Electron 正式启动（packaged）→整数运行时→目录页只读真机 | packaged 状态可达（解除 `static-product-entry.mjs:15` 阻断的决议路径）；错站 409；非 win32/无 enrollment 明确失败文案 | 安装态截图+日志；enrollment 工具演练 |
| T04 Syslog 接管 | Windows+回环设备 | `pytest tests/test_v2*syslog*` + Electron 真机双协议收发 | TCP/UDP 同端口混收不串序；单协议绑定失败显示部分可用；排空未确认禁止报完整（计数差=0 冒报）；Raw fsync 后回执可冷读 | 双协议原始报文样本+回执对账表 |
| T05 QuickPing 正式桥 | Windows+日志回环 | 现有 QP 套件+`test_electron_v2_integer_quick_ping`（上轮 42 passed 基线） | 主备独立对账：发送/成功/丢包逐目标一致（允许书面登记的快照滞后差并注明）；进程退出未确认禁止释放 IP | 主备对账表（原始样本计数 vs DB） |
| T06 Heartbeat 接管 | Windows+回环 | Heartbeat 套件+真机常驻 ≥1h | GAP 不计丢包（分母=已发送）；停机后进程/连接=0 遗留；内存 1h 斜率≈0（登记 RSS 起止值） | 1h 资源曲线 |
| T07 轨旁接管 | Windows+合成设备（后现场） | 轨旁定向套件（统计/快照/导出）+HTTP→Worker→XLSX 逐格比对 | **12 列字段与顺序零漂移**；规划缺失计划数为空非 0；stale 当前值为空；双向光衰 30 分钟窗界（±1µs）回归全过 | 逐格 diff 报告；无规划/同名三型场景各一 |
| T08 统一停机归档 | Windows 正式环境 | Ground 停机故障注入（缆拔/杀进程/写失败三类） | 五步逐项留痕；封段失败任务终态=FAILED/SEAL_FAILED 且不生成 ZIP；正常取消=SEALED_PARTIAL 不冒称完整；停机后可立即新业务（新任务启动成功） | 故障注入矩阵 |
| T09 任务四级进度 | 集成+Electron | JobCenter 套件+真机页面 | 常驻任务可在任务中心见采集/落地/解析/业务四态；取消不新建连接（连接数回落计时登记）；恢复幂等重放新增=0 | 页面截图+任务快照 |
| T10 历史维度与回放 | 集成+低配性能 | 回放套件+同窗同 MR 分母/零值/空窗/偏移/截断对账 | 常用视口 P95 ≤500ms（注明硬件/数据量）；峰值/丢包事件不被聚合抹去（抽检 3 事件原始可回溯）；cursor 移动不重查整窗（查询计数=0 新增 或登记值） | 性能报告（P50/P95/数据量/硬件） |
| T11 MR/MESH 证据轴 | 集成（合成日志）+真实样本 | MESH/MR 解析套件+真实日志样本池 | 百万行流式解析峰值内存登记且无整载入；未知字段保留原文不虚构；解析器升级前后事实对账（差异逐条解释） | 样本池清单+对账 |
| T12 轻量包升级 | 集成（双根隔离）+Windows | 双根 HTTP+Worker 往返（D26 基线扩维） | V1→当前版直升（不要求逐版）一次成功；重放 10 次新增事实=0；错站/错根拒绝且目标库字节不变（SHA 登记）；从机新增 AP 保留数=主机汇总数 | 双根对账+SHA 前后值 |
| T13 整站复制打开 | Windows 正式环境 | 停机一致性检查→复制→独立进程打开查询/回放/导出 | 复制件完整性校验 0 报错；未验复制件禁止写（写入尝试被拒）；混站静默覆盖=0 | 一致性报告 |
| T14 接入区间/运行片段 | 集成（合成+已登记真实样本） | 新模型套件（新建） | 每区间含车辆/MR/AP/链路/起止/双端 RSSI/可信度/证据指针；同区间两次经过=两片段；无定位时推断字段必带可信度≠实测 | 模型样例数据对账 |
| T15 车辆质量模型 | **数据条件**：V2 现场样本后才验收业务值 | 模型套件+样本回溯抽检 | 加权统计（分母=实际发送数）；每结论可回溯样本行；无样本时只许空模型验收（登记「数据未积累」） | 样本量+回溯抽检记录 |
| T16 专项报告 | Windows 原生 Excel/WPS（如适用） | 报告生成→原生打开逐格核对 | 八类报告逐类有样本；报告含数据范围/基础资料版本/解析器版本/规则版本/覆盖情况五要素；旧报告在设备改名后仍可解释 | 报告样本+版本要素截图 |
| T17 诊断与容量 | Windows 正式环境 | 诊断页+导出包检查 | 诊断包不含明文密码/整库/大日志（清单核验）；磁盘低限时先停分析/压缩后停采（顺序留痕）；容量估算与实际占用偏差登记 | 诊断包清单 |
| T18 低配长稳 | **真机**：2C4G 与 4C8G 各一档 | 8h→24h→72h 分段台账（不可跳级宣称） | 每段：RSS 无单调无界增长（斜率+终值登记）、已确认丢失=0、切站 ≤2s 抽测、停机遗留连接=0 | 分段资源台账原件 |
| T19 安装/便携共存 | Windows 安装态 | 安装/卸载/升级/回退/便携重定位全流程 | 与旧版哨兵互不触碰（注册表/数据/profile 三查）；安装版与便携版同 SHA 构建 | 流程留痕+SHA |
| T20 压缩保留 | 集成+故障注入 | 压缩/回收套件+断电点注入 | 未封段文件禁止压缩（尝试被拒计数）；未到期/被引用/已锁定三检全过才回收；回收前解析完成性可证 | 策略执行日志 |
| T21 历史补账与退役 | 文档+回归 | C15 逐项登记+消费者套件全绿 | 013~019/068/069 逐项有结论（继承/等效/不再适用三选一+证据）；每退役项有「新链对账一致」报告；旧读回退路径保留至切换验收后 | 补账表更新（走台账流程，本文件不代改） |

## 4. 环境分层与禁止替代

| 层 | 能证明 | 不能证明 |
|---|---|---|
| 单元/集成（Linux/Win 隔离） | 逻辑、契约、幂等、合成数据正确性 | Windows 句柄/ACL/安装态/真机性能 |
| 端到端（Electron 真机回环） | 正式入口→后端→落盘→读回整链（回环设备） | 现场设备协议差异、长稳 |
| Windows 正式安装态 | 打包/升级/便携/注册表共存 | 现场采集 |
| 真实设备/现场数据 | 协议与业务对账 | 低配性能（需另测） |
| 低配真机+长稳 | §25.3 全部硬指标 | 功能正确性（需另有业务验收） |

任何任务的验收单必须注明所处层级；跨层引用证据须标「相邻证据」且状态不得借此升级
（对齐矩阵证据索引的原规则）。

---

## 复核补充（第四轮，2026-12-22）

1. **数据库锁等待**：规范 §25.3 未给数值阈值，原文未立门槛——这不是降标，
   是无标准可依。处置：T02 须定基线方法（采集负载下 `busy_timeout` 等待
   的 P95 与超时计数），T18 真机验收时登记实测值并改签阈值；
   在此之前该项记 **NOT VERIFIED**。现状代码锚点：Ground 仓储默认
   `busy_timeout_ms=10_000`（`ground_unattended_repository.py:6580`），
   部分写路径用 500ms——两档并存须在 T02 统一口径。
2. **T07 须含真实 H3C**：原文只写「合成设备（后现场）」，收紧为：
   合成通道全过后必须以真实 H3C 交换机+AC 样本（型号/固件登记）复验
   LLDP/光诊断原文与 12 列对账，否则 T07 只能记 PARTIAL。
3. **命令包名订正**：Electron 包名 `netconsole-desktop-electron`、
   Renderer 包名 `netconsole-desktop-renderer`（各 `package.json` 实测），
   §2 的 `<electron>` 占位符以此为准；Python 解释器正式环境为
   `.\.venv\Scripts\python.exe`（Windows）或同等 venv（云端），占位符不得
   解读为系统 Python。
4. **性能验收前置**：T10/T18 的 P95 门槛必须先绑定基准数据集定义
   （数据量、目标/车辆/AP 数、并发、时长、硬件，如规范 §25.3 注）。
   杭线 23.45GB 数据集不在仓库可见范围，T02 须给出可复现的基准集
   构成（脱敏样本或合成生成器+真实分布参数），未定义前性能项一律
   NOT VERIFIED，禁止以小样本结果宣称达标。
