# W296｜业务场景矩阵

## 1. 评定口径

本矩阵绑定 `nc-v2` 基线 `9d2b3510358de1e63dd688dca97a763170a42bbb`。`TEST ASSET` 只表示仓库存在相关测试源码且本轮读过其实现；由于当前工作区 `python -m pytest` 报 `No module named pytest`，没有把它写成已执行通过。

| 标记 | 含义 |
|---|---|
| CODE VERIFIED | 当前源码能追踪到相应实现或保护条件 |
| TEST ASSET | 有相关测试/fixture，但本轮未执行 |
| PRODUCT TEST ASSET | 测试从隔离 V2 Product API/子进程进入，而非仅调用函数 |
| SIMULATION REQUIRED | 需要协议模拟器或可控 native child 才能重复 |
| GOLDEN DATA REQUIRED | 需要带来源、哈希和期望结果的真实/核证样本 |
| REAL FIELD REQUIRED | 需要 Windows、真实设备、现场网络或真实 Electron |
| NOT VERIFIED | 当前证据不足，不能以源码或测试文件替代 |
| BLOCKED | 本轮因环境/权限无法执行 |

## 2. MR/MESH/WMESH 时间场景

| ID | 场景 | Product/代码入口 | 当前测试资产与实际方式 | 四库/Raw 检查 | 当前覆盖结论 | 下一步证据 |
|---|---|---|---|---|---|---|
| T-01 | 设备时间晚于接收，允许范围 | Online MR parser/query；WMESH Syslog runtime | `test_d31_online_mr_late_raw.py`：隔离 SQLite/Raw 重建；`test_online_mr_time_alignment.py`：纯对齐数学 | Raw/数据库局部；未证明 Product 四库回读 | CODE VERIFIED；TEST ASSET；执行 BLOCKED | Product 入口 + device/receive/event 三字段 |
| T-02 | 晚于接收 5/30/60 秒 | `wmesh_event_parser.py` -> `syslog_runtime.py`；Online MR query | 有迟到 Raw/offset 资产；没有三档阈值和内部指标 latest/page 的明确断言 | WMESH Raw 保护有代码证据；Online MR 缺策略验证 | PARTIAL；GOLDEN DATA REQUIRED | 脱敏 WMESH/MR 样本、质量分布、阈值决策 |
| T-03 | 设备时间早于接收 | 同 T-01 | 对齐数学测试覆盖负偏移模型；未见完整 Product/Raw 回读场景 | 未验证 Facts/Current/History 的负偏差保留 | TEST ASSET；NOT VERIFIED | 正/负偏差成对 fixture，跨查询分页 |
| T-04 | 时区偏移与 UTC | parser、session alignment、时间查询 | `test_online_mr_time_alignment.py`、`test_timezone_runtime.py`、`test_d33_online_mr_main_link_time.py`；主要是函数/SQLite 合同 | 未证明同一输入在 Windows/Linux 时区一致 | TEST ASSET；REAL FIELD/跨平台 REQUIRED | 固定 TZ 的 parity 运行及原始偏移保留 |
| T-05 | 时间字段缺失/无效 | parser + Raw-first 入口 | `test_d33_online_mr_main_link_time.py` 有不确认/旧 schema 场景；Ground Syslog 测试有字段校验 | 需断言 Raw 有、Facts 不伪造、Current 不覆盖 | TEST ASSET；NOT VERIFIED | 缺字段三件套：missing device/receive/invalid |
| T-06 | 跨来源时间交错 | `online_mr/query_service.py` timeline | `test_online_mr_query_service.py` 等查询资产；未见三来源交错后的全局 sort 断言 | 未覆盖 Facts/Current/History 共同 timeline | CODE GAP EVIDENCE；TEST GAP | 加三源 interleave fixture、stable tie-break、merge 后分页 |
| T-07 | Ground WMESH 查询 | Ground API -> repository/monitoring/raw_query | `test_ground_unattended_timeline_v2.py`、`test_ground_unattended_monitoring.py`：临时 SQLite/UI read model | repository list 与 monitor/raw 的时间键未被同一场景对照 | CODE VERIFIED；CONTRACT NOT VERIFIED | 同记录反序 event/receive 的 list/monitor/raw 对账 |
| T-08 | 历史时间分页 | History/query services | `test_ground_unattended_history_query.py`、`test_v2_persistent_collection_tasks.py` 有 cursor/稳定分页资产 | 未覆盖 MR 三来源时间键与 UI 回放 | TEST ASSET；NOT VERIFIED | 重复 cursor、边界、并列时间、跨来源分页 |

## 3. FIT-AP 身份与地址场景

| ID | 场景 | Product/代码入口 | 当前测试资产与实际方式 | 四库/Raw 检查 | 当前覆盖结论 | 下一步证据 |
|---|---|---|---|---|---|---|
| F-01 | 同设备 DHCP 改址 | `POST .../catalog/ac-fit-ap-resources/change-address` -> management address period | `test_v2_fit_ap_retired_dhcp_replay.py`：合成 Product chain/native handle；`test_v2_fit_ap_dhcp_publication_recovery.py`：Windows-only actual writer exit | 读 Tasks/History/Raw，并检查 address periods；Current 局部 | PRODUCT TEST ASSET；Windows case BLOCKED | G1 DHCP sequence + real Product recovery |
| F-02 | 不同设备同 IP | FIT-AP discovery/register | `test_fit_ap_identity_reconciliation.py`：repository reconciliation；`test_v2_persistent_fit_ap_resources.py`：synthetic repository/Product | 身份冲突局部有断言；无现场并发地址复用 | CODE VERIFIED；GOLDEN DATA REQUIRED | 交错 observations，确认不合并、不覆盖 Current |
| F-03 | MAC 不变、IP 变化 | change-address + identity mapping | DHCP replay/identity tests；合成输入 | 旧/新 `address_id`、receipt 与历史可查；未运行 | TEST ASSET；执行 BLOCKED | Product API 端到端对账 |
| F-04 | 设备换机 | discovery register replacement | `test_v2_fit_ap_retired_dhcp_replay.py`：退役、确认 predecessor、新 device、位置继承；不是 Windows crash test | Static replacement edge、segments、point metadata、Raw/History 有断言 | PRODUCT TEST ASSET；FIELD NOT VERIFIED | G1 物理证据及现场 AC 输出 |
| F-05 | 旧设备退役 | catalog device DELETE / discovery repository | DHCP replay、assignment/mac period 测试 | Static/历史有资产；没有实际采集停止/Current 不再更新的 Product 场景 | PARTIAL | 退役后采集选择与 Current 保护 |
| F-06 | 新设备接管位置 | explicit replacement path | `test_v2_fit_ap_retired_dhcp_replay.py`、`test_v2_fit_ap_assignment.py`：位置继承/旧证据隔离 | Static 有断言，Raw/Facts/Current/History 全链未运行 | TEST ASSET；FIELD NOT VERIFIED | 对账旧新设备各自 task/raw/history |
| F-07 | 历史地址缺失 | discovery/replacement validation | identity reconciliation 冲突测试；未见“缺 predecessor 仅 unknown、不猜测”的完整 Product fixture | 不应生成 guessed address/history；未运行 | NOT VERIFIED | 缺地址历史 + 误导同 IP 的拒绝测试 |
| F-08 | 地址复用 | address period + replacement | DHCP replay 覆盖同一设备地址文字复用；未覆盖不同设备地址复用现场时序 | 需要两个 device_id、两个地址周期、各自 receipt | PARTIAL；GOLDEN DATA REQUIRED | 旧周期关闭、新设备显式证据、回读隔离 |

## 4. 统一采集生命周期场景

| ID | 场景 | Product/代码入口 | 当前测试资产与实际方式 | 四库/Raw/资源检查 | 当前覆盖结论 | 下一步证据 |
|---|---|---|---|---|---|---|
| L-01 | 正常启动 | Electron Product -> catalog child -> owners | `test_v2_persistent_collection_tasks.py`：隔离存储任务生命周期；各 Product owner tests | Tasks/session/receipt/facts/current/history 局部或完整 | CODE/TEST ASSET；执行 BLOCKED | Windows Product smoke + per-source receipt |
| L-02 | 重复启动/幂等 | resident plan/start + scheduler admission | scheduler duplicate tests、resident plan recovery assets | admission/task 防重有局部断言；需同一 Product 请求对账 | TEST ASSET；NOT VERIFIED | 相同 generation/idempotency 与新 generation 对照 |
| L-03 | 单源停止 | resident stop/drain | `test_v2_product_cross_source_managed_drain.py`：边界参数、独立 probes；`test_v2_native_three_source_pause.py`：Syslog/Probe | 任务、Raw、History 和剩余源有断言；真实资源未测 | PRODUCT TEST ASSET；Windows REQUIRED | 单源停、其他 source 运行的进程/Socket 证据 |
| L-04 | 全局停止 | resident plan stop | cross-source drain、persistent tasks | STOP/REVOCATION/terminal 有资产；真实 Electron 未测 | PARTIAL | 所有源 drain 结果、资源释放和 UI 状态 |
| L-05 | 排空超时 | native drain owners + task finish | cross-source managed drain、persistent task drain retry | `DRAIN_UNCONFIRMED`/evidence preservation 有代码/测试资产 | TEST ASSET；执行 BLOCKED | Windows 真正阻塞子进程、句柄/Socket 证据 |
| L-06 | 采集器异常退出 | owner writer/collector | `test_v2_collection_engine.py`：fake adapter/sink；resident recovery tests：合成异常 | Raw/terminal protection 局部有断言；不是现场 collector | TEST ASSET；SIMULATION REQUIRED | Product child 退出矩阵及每源 terminal policy |
| L-07 | Electron 异常退出 | packaged Electron -> Backend child | `test_v2_native_three_source_pause.py` 使用 subprocess writer；不是 packaged Electron；`test_electron_runtime.py` 为 runtime contract | 不能证明真实进程树、句柄和 appData 恢复 | NOT VERIFIED；REAL FIELD REQUIRED | Windows Electron 强退、重启、build ID/日志 |
| L-08 | 冷启动恢复 | resident journal + recovery claim | `test_v2_resident_mixed_syslog_probe_recovery_gap.py`：closed/interrupted writer、stage faults；native pause latest | plan journal/task/raw/facts 断言较丰富；未运行 | PRODUCT TEST ASSET；执行 BLOCKED | Windows 冷启动 + 多代次/多源 |
| L-09 | 多源并发 | resident owner + shared admission/special listeners | `test_v2_product_cross_source_managed_drain.py`、`test_v2_native_three_source_pause.py`；MonkeyPatch probe/fping、UDP socket、synthetic SSH | 任务/Raw/History/Current 有断言；资源预算实机未证 | PARTIAL | Windows 进程/Socket/句柄/预算报告 |
| L-10 | 单源失败、其他继续 | source owner + drain | cross-source missing evidence parameterization、persistent task failures | 失败证据保护和其他源继续有资产；未运行 | TEST ASSET；NOT VERIFIED | 一个真实/模拟源失败时的全局 UI 和 Current 保护 |
| L-11 | staged explicit stop 后 writer kill | latest resident plan | `test_v2_native_three_source_pause.py`（pause/explicit-stop 参数）；`test_v2_resident_mixed_syslog_probe_recovery_gap.py`（stage/fault matrix） | 原始 Raw、tasks/sessions/admissions/history facts/current、journal/stage 有断言 | CODE/PRODUCT TEST ASSET；Windows NOT VERIFIED | 复跑最新 HEAD，保留 Windows process-exit evidence |

## 5. 证据缺口总览

| 领域 | 已有代码 | 已有测试资产 | 当前缺少 |
|---|---|---|---|
| MR/MESH 时间 | CODE VERIFIED，部分策略不一致 | parser、alignment、timeline/query 测试资产 | 5/30/60s、时区 parity、全局 merge/page、Golden |
| FIT-AP | CODE VERIFIED，IP 非身份 | identity、DHCP、replacement、resource tests | G1 DHCP/address reuse、Windows crash、现场物理证据 |
| 生命周期 | resident journal、finite drain、three-source recovery | Product child/SQLite/Raw tests | pytest 执行、Windows Electron、资源释放、真实设备 |
| 环境 | `requirements-test.txt` 声明 pytest；CI 有安装步骤 | CI workflow | 当前工作区无 pytest；本轮无测试执行证据 |
