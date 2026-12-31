# W293–W295｜跨领域缺口报告

## 基线与交付状态

| 项目 | 值 |
|---|---|
| 仓库 | `wxj183589/NetConsole` |
| 分支 | `cw/w293-w295-audit` |
| 审计基线 | `722534c1c46fdf6fe509d28e29c75e8b53eadbf4` |
| 基线提交 | `fix(vehicle-quality): verify admitted cross-source assignment` |
| 生产代码修改 | 0 个；仅新增审计报告 |
| PUSHED | 待本轮提交并核对远端 SHA |
| INTEGRATED | NOT VERIFIED；未合入 `nc-v2` |
| Windows/现场 | NOT VERIFIED |

## 缺口矩阵

| ID | 专项 | 级别 | 状态 | 代码/调用链 | 复现条件 | 现有测试 | 缺失证据与建议 | 影响 |
|---|---|---:|---|---|---|---|---|---|
| T293-01 | MR/MESH 时间 | P1 | VERIFIED（源码）/NOT VERIFIED（现场） | Online MR parser 写入 device_time；query_service 优先 device_time，latest 取 MAX | 设备时间比 collector 晚 5/30/60 秒，查询内部指标和 latest | `test_d31_online_mr_late_raw.py`; `test_online_mr_time_alignment.py` | 增加偏差分级和内部指标时间分页测试；用阿叮脱敏 WMESH 样本确认协议入口 | 未来时间、分页边界、跨源对齐 |
| T293-02 | MR/MESH 时间 | P1 | VERIFIED（源码）/NOT VERIFIED（接口） | `_database_timeline` 分来源排序后直接 append | analysis/switch history/realtime 三表时间交错，调用 timeline | 有查询/timeline 测试资产，未执行且未见跨源交错断言 | merge/sort 后分页；增加稳定 tie-break 和 cursor 测试 | History 时间轴顺序/连续性 |
| T293-03 | MR/MESH 时间 | P2 | VERIFIED（源码）/NOT VERIFIED（跨平台） | naive datetime + `.timestamp()` + local `fromtimestamp` | 相同日志在不同 TZ/Linux/Windows 运行 | parser 测试资产 | 明确协议时区或 Session 时区；跨平台 parity fixture | epoch、排序、导出 |
| T293-04 | Ground WMESH 时间 | P1 | VERIFIED（源码）/PARTIAL（契约） | repository 列表按 receive_time；monitoring/raw 按 event/device time | event 与 receive 顺序相反，比较列表/监控/Raw 查询 | Ground WMESH/monitoring/query 测试资产 | 明确 API 是 receive/event window，字段双保留并同一分页语义 | 页面顺序、筛选、重复/遗漏 |
| T293-05 | WMESH 实时质量 | P2 | PARTIAL | Syslog `_quality` >=5s -> CLOCK_OFFSET；event_time 回退 receive | 对 1009 条样本核对 data_quality、event_time_source | Syslog parser/runtime 测试资产 | 需要脱敏原文、入口、时区、偏差分布 | 不能确认阿叮统计落在哪条代码路径 |
| T293-06 | MR/MESH 时间 | P2 | VERIFIED（源码） | radio_statistics 有 device_clock 却标 `collector_prefix` | 解析包含 display clock 的 radio statistics block | 未见 source 标记专测 | 定义 source 语义并补断言 | 审计和回放时间来源解释 |
| I294-01 | FIT-AP 身份 | P1 | CODE VERIFIED/REAL NOT VERIFIED | integer device ID + address period + MAC/serial + explicit replacement | 同 AP 改 IP；旧 IP 重用；不同 MAC/serial 换机 | `test_v2_fit_ap_retired_dhcp_replay.py`; `test_v2_fit_ap_dhcp_publication_recovery.py`; identity tests | G1/G2 脱敏 DHCP churn，核对 Current/History/Raw receipt | 身份合并、历史追溯 |
| I294-02 | FIT-AP 身份 | P2 | PARTIAL | weak row 可能按 AC-scoped name + unique strong candidate coalesce | 缺 MAC/serial、同名 AP、APID 变化的现场 AC 输出 | `test_fit_ap_identity_reconciliation.py` | 以真实命令输出确认 name/APID 的唯一性；禁止现场未知时静默合并 | 误合并或重复资源 |
| C295-01 | 统一采集 | P1 | PARTIAL | finite SSH owners 走 shared admission；Syslog/Quick Ping/Heartbeat 为特殊 native lifecycle | 多源并发、暂停/排空、子进程/Socket 仍在时切换局点 | 最新三源 pause test；大量 recovery tests | Windows 进程树、socket、句柄和资源预算证据；ROG 定义 exception contract | 资源泄漏、误伤、恢复不完整 |
| C295-02 | 统一采集 | P1 | CODE VERIFIED/EXECUTION NOT VERIFIED | resident plan journals bind generations, tasks, raw/history; recovery claims exact owners | 强退发生在 stage/activation/bind/drain 边界 | `test_v2_native_three_source_pause.py`; cross-source drain tests | Windows 冷启动恢复和真实日志；不得用 Linux 通过替代 | 驻留计划恢复/证据连续 |
| C295-03 | 旧 runtime 隔离 | P1 | PARTIAL | `api/main.py` imports old OnlineMrApplicationService/JobCenter; `electron_runtime.py` legacy guards | packaged import graph/frozen launcher reachable path | architecture guards pass | Windows frozen import/entrypoint evidence，确认非 Product 旧消费者不在正式打包 | V1 runtime 误接入 |
| C295-04 | 测试环境 | P1 | BLOCKED | targeted pytest commands unavailable | `python -m pytest` | source assets exist | provision approved venv/CI runner; no local bypass | 不能把测试文件当通过 |
| C295-05 | Golden/现场 | P1 | NOT VERIFIED | `tests/golden` README 目前只登记 device_inventory | MR/MESH/FIT-AP真实样本核证 | fixtures and synthetic tests exist | 建立 G1/G2 manifest、hash、parser version、expected facts | 真实业务语义无法定标 |

## 业务域覆盖总览

| 域 | 代码能力 | 测试资产 | G0/G1/G2 数据 | 模拟器/故障注入 | 真实现场 |
|---|---|---|---|---|---|
| AC/FIT-AP | CODE VERIFIED | fixtures + Product tests；执行 BLOCKED | G0/G1 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| Switch/LLDP | CODE VERIFIED | adapter/owner/recovery tests；执行 BLOCKED | G0/G1 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| Trackside AP | consumer/proof CODE VERIFIED | tests exist | G1 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| Quick Ping | native Product/task/raw evidence chain CODE VERIFIED | fping/native Product tests | G0 synthetic; G1/G2 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| Heartbeat | scheduler + native application + recovery CODE VERIFIED | heartbeat Product/recovery tests | G0 synthetic; G1/G2 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| Syslog | TCP/UDP Raw/Facts/History lifecycle CODE VERIFIED | stress/recovery/transport tests | G0 fixtures; G1/G2 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| MR/MESH online | session/parser/query CODE VERIFIED | parser/time alignment/late Raw tests | G0 fixture; G1/G2 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| MR/MESH offline | parser/storage/query CODE VERIFIED | parser, rebuild, archive tests | `tests/fixtures/...` is a test fixture, not a registered Golden manifest | SIMULATION REQUIRED | REAL FIELD REQUIRED |
| Unattended/Job Center | resident plans/tasks/history CODE VERIFIED | latest three-source pause test + recovery tests | G0 synthetic; G1/G2 NOT VERIFIED | SIMULATION REQUIRED | REAL FIELD REQUIRED |

## 环境与证据边界

- 本轮在 Linux 独立 worktree 只读审计；没有访问 Windows 本机文件系统，也没有修改 V1 数据、四库、Raw、日志或生产代码。
- 审计期间远端从 `3b7374d35b5b3b7070f474f8acbdab1e77c0db79` 前进到本报告基线；增量为车辆质量跨来源分配漂移校验（`src/netconsole/backend/v2_cross_source_vehicle_quality.py`、`src/netconsole/backend/v2_vehicle_quality_report.py` 及对应测试）。该提交已被纳入本分支审阅，未改变 W293 时间实现或 W294 身份模型。
- `python -m pytest ...` 当前失败为 `No module named pytest`，因此所有 pytest 结果都写为 **BLOCKED/NOT RUN**，没有把测试文件存在写成通过。
- 已运行并通过：`python -m scripts.check_workspace_layout`、`python -m scripts.architecture.check_runtime_paths`、`python -m scripts.architecture.check_product_architecture`。这些只能证明布局/架构静态护栏通过，不能证明 E2E、Windows 或现场通过。
- `tests/golden/README.md` 当前声明的 Golden 子目录为 `device_inventory`；MR/MESH、FIT-AP、Syslog 等仓库 fixture 尚未提供本轮所需的 G0/G1/G2 manifest 证据。

## ROG 可直接拆分的工作项

1. **时间契约：** 决定 Online MR 内部指标对超阈值 device clock 的保留/回退策略，补 T293-01/T293-02/T293-03 测试。
2. **WMESH 对齐：** 用阿叮脱敏样本确认 1009 条记录的来源表、解析入口、时区和 `event_time_source/data_quality` 分布。
3. **FIT-AP G1：** 建立“同设备改 IP、IP 复用、换机、退役、位置继承”的不可变样本包，逐条对账整数 ID、地址周期、MAC/序列号、Raw/Facts/Current/History。
4. **统一生命周期：** 为 Syslog listener、Quick Ping/Heartbeat subprocess 和 finite SSH 定义共享预算/例外契约，提供 Windows 进程/Socket/句柄证据。
5. **Product 打包隔离：** 证明旧 Web API、旧 Online MR application service 和旧 Electron runtime 只属于非 Product/兼容路径，不能从正式 frozen Product 入口到达。
6. **测试环境：** 使用 CI 或批准的 venv 执行定向测试；返回每个文件的真实结果，而非沿用旧报告数字。

## 本轮交付判定

- W293：**PARTIAL**；有明确代码风险和可复现测试任务，但真实 1009 条样本未核证。
- W294：**PARTIAL**；身份/地址/换机代码链清楚，真实 DHCP/换机未验证。
- W295：**PARTIAL**；主要 Product 调用链已追踪，特殊生命周期和 Windows 资源证据未验证。
- 生产代码修复：**NONE**；按用户指令本轮不修改生产实现。
- 分支提交：报告提交后标记 **PUSHED**；`nc-v2` 集成保持 **NOT VERIFIED**。

