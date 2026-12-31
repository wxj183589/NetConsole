# W297｜自动化测试覆盖审计

## 1. 基线与方法

| 项目 | 值 |
|---|---|
| 审计基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w296-w297-contracts` |
| 范围 | W296 的 T-01–T-08、F-01–F-08、L-01–L-11 |
| 生产代码修改 | 0 |
| 测试执行 | BLOCKED：当前环境无 `pytest` 模块 |
| Windows/真实 Electron | NOT VERIFIED |
| 现场/Golden 数据 | NOT VERIFIED |

本轮不是按文件名推断覆盖，而是打开测试源码，区分了纯函数、临时 SQLite、FastAPI TestClient、隔离 Product child、Windows-only native control 和真实现场之间的证据边界。测试文件存在不等于执行通过；历史报告中的 passed 数字也不作为本轮结果。

## 2. 测试环境审计

### 2.1 当前阻断

本工作区执行：

```text
$ python -m pytest --version
/opt/codex/runtimes/codex-primary-runtime/dependencies/python/bin/python: No module named pytest
```

因此本轮没有运行任何 pytest 目标，也没有安装全局依赖、重建 venv 或修改依赖文件。此项状态为 `BLOCKED`，不是项目依赖声明缺失。

### 2.2 项目声明和正确启动方式

项目已经在 `requirements-test.txt` 声明 `pytest>=9.1.1`，`requirements-dev.txt` 通过 `-r requirements-test.txt` 引入；`constraints.txt` 提供锁定约束。CI 在 `.github/workflows/engineering-hardening.yml` 使用 Windows Python 3.13.9、隔离 `.venv-ci` 和 `pip install -c constraints.txt -r requirements-dev.txt`。

Windows 开发环境的正确步骤（由 ROG/验收环境执行，本轮不代执行）：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c constraints.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

Renderer/Electron 依赖按锁文件安装：

```powershell
pnpm --dir apps\desktop_renderer install --frozen-lockfile
pnpm --dir apps\desktop_electron install --frozen-lockfile
```

建议的 W296 定向命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_d31_online_mr_late_raw.py `
  tests\test_online_mr_time_alignment.py `
  tests\test_d33_online_mr_main_link_time.py `
  tests\test_ground_unattended_timeline_v2.py `
  tests\test_fit_ap_identity_reconciliation.py `
  tests\test_v2_fit_ap_retired_dhcp_replay.py `
  tests\test_v2_persistent_fit_ap_resources.py `
  tests\test_v2_persistent_collection_tasks.py `
  tests\test_v2_product_cross_source_managed_drain.py `
  tests\test_v2_native_three_source_pause.py `
  tests\test_v2_resident_mixed_syslog_probe_recovery_gap.py
```

该命令仍不能替代 Windows/现场验收；其中部分测试使用 `windows_control` 或 `skipif(os.name != "nt")`，Linux 只能报告未执行或跳过原因。

## 3. 时间语义覆盖审计

| W296 场景 | 现有测试 | 实际覆盖方式 | Raw/四库 | 恢复/重复执行 | 缺口与状态 |
|---|---|---|---|---|---|
| T-01 设备时间晚于接收 | `test_d31_online_mr_late_raw.py` | `create_app` + FakeLocalProcessAdapter + 合成 Raw + Online MR HTTP route；不是 Electron | Online MR SQLite、Raw/parse issue 有检查；不是完整四库 | 可重复临时目录；无当前执行结果 | 有迟到 Raw 资产，但没有统一 Product 时间契约；BLOCKED/NOT VERIFIED |
| T-02 5/30/60s 超阈值 | `test_d31_online_mr_late_raw.py`、Ground Syslog tests | 有 late fixture 和 WMESH 字段校验，但未发现三档偏差矩阵 | WMESH Raw-first 有代码证据；Online MR latest/page 未完整检查 | 无恢复场景 | 缺阈值、quality、event source、latest/page 断言；NOT VERIFIED |
| T-03 设备时间早于接收 | `test_online_mr_time_alignment.py` | `SessionTimeAlignment` 纯数学；负偏移仅作为 outlier/模型输入，不是 Product Raw 回放 | 不检查四库 | 纯函数可重复，未执行 | 缺 parser -> Product -> History 的负偏差场景；NOT VERIFIED |
| T-04 时区/UTC | `test_online_mr_time_alignment.py`、`test_timezone_runtime.py`、`test_d33_online_mr_main_link_time.py` | Online MR 合成 HTTP/SQLite 路由有 UTC/CST 字段和 `time_evidence` 断言；不是真实跨 OS | Raw/旧 DB 不变有部分断言 | 临时目录；未执行 | 缺固定 Windows/Linux 时区 parity 和 offline MESH epoch；NOT VERIFIED |
| T-05 时间缺失/无效 | `test_d33_online_mr_main_link_time.py`、Ground Syslog field tests | HTTP read model 将坏 clock 标为 `unconfirmed`；测试构造历史 SQLite 缺 provenance | 不检查所有 Raw/Facts/Current/History | 可重复；未执行 | 缺正式 Product parse failure 保留 Raw、Current 不覆盖；PARTIAL |
| T-06 跨源交错 | `test_online_mr_query_service.py`、`test_ground_unattended_timeline_v2.py` | 查询/时间线测试资产；Ground 测试验证 dual times 和过滤；未找到三来源 interleave merge 断言 | 局部临时 DB | 无跨源恢复 | 全局 merge/sort、tie-break、cursor 缺测试；NOT VERIFIED |
| T-07 Ground WMESH | `test_ground_unattended_timeline_v2.py`、`test_ground_unattended_monitoring.py` | FastAPI TestClient + repository 临时数据；监控/Raw 查询分别有测试 | Ground local DB/read model；非四库 Product | 可重复；未执行 | 未在同一记录上对比 list/monitor/raw 的 receive/event window；PARTIAL |
| T-08 历史分页 | `test_ground_unattended_history_query.py`、`test_v2_persistent_collection_tasks.py` | 有 Ground 查询和 collection history cursor；不是 MR 三来源 timeline | History/Tasks 局部 | 有 cursor 场景；未执行 | 缺同时间/跨源/插入稳定性和 UI 回放；NOT VERIFIED |

## 4. FIT-AP 身份覆盖审计

| W296 场景 | 现有测试 | 实际覆盖方式 | Raw/四库 | 缺口与状态 |
|---|---|---|---|---|
| F-01 DHCP 改址 | `test_v2_fit_ap_retired_dhcp_replay.py`；`test_v2_fit_ap_dhcp_publication_recovery.py` | 前者是合成 Product chain + native handle emulation；后者明确 `skipif(os.name != "nt")`，需要 Windows CONTROL/actual process exit | DHCP replay 读取 task/history/raw；publication recovery 检查 pending proof/数据库快照 | Linux 未执行；真实 DHCP 未验证；PARTIAL/BLOCKED |
| F-02 同 IP 不同设备 | `test_fit_ap_identity_reconciliation.py`、`test_v2_persistent_fit_ap_resources.py` | repository reconciliation 和 Product resource fixture；没有现场并发 DHCP | identity conflict 局部；Current/Raw 完整跨设备对账缺失 | 缺 G1 地址复用时序；NOT VERIFIED |
| F-03 MAC 不变 IP 变 | `test_v2_fit_ap_retired_dhcp_replay.py`、`test_v2_fit_ap_mac_periods.py` | 合成改址与物理证据 period | address period/Raw receipt 局部 | 未执行；缺 Product API 完整回读；PARTIAL |
| F-04 换机 | `test_v2_fit_ap_retired_dhcp_replay.py`、`test_v2_fit_ap_assignment.py` | 合成 Product route，显式 predecessor，检查新整数 ID、replacement edge、segments/point metadata | Static 和任务 Raw/History 有资产 | 现场 AC/MAC/serial 未核证；PARTIAL |
| F-05 退役 | DHCP replay、`test_v2_fit_ap_mac_periods.py` | repository/Product delete path；不覆盖退役后的采集选择 | 历史保留有局部检查 | 缺 retired 后 owner/Current 行为；NOT VERIFIED |
| F-06 位置接管 | DHCP replay、assignment tests | 只断言位置元数据继承和身份分离；非真实设备 | Static 有；四库独立新事实需补强 | 缺旧/新 device 全证据矩阵；PARTIAL |
| F-07 历史地址缺失 | identity reconciliation/resource tests | 有冲突、unknown、ambiguous 等局部断言；没有专门的 missing predecessor Product contract | 未证明不生成 guessed History | 缺测试；NOT VERIFIED |
| F-08 地址复用 | DHCP replay 中同设备地址文字 round-trip | 证明同一设备不同 address period 不等同；不等于不同设备复用 IP | History/Raw 局部 | 缺两个 device_id + 同 IP + 交错 observation 的 Golden；NOT VERIFIED |

## 5. 采集生命周期覆盖审计

| W296 场景 | 现有测试 | 实际覆盖方式 | 四库/Raw/资源 | 缺口与状态 |
|---|---|---|---|---|
| L-01 正常启动 | `test_v2_persistent_collection_tasks.py`、各 Product owner tests | persistent task/repository 级；部分 Product TestClient | Tasks/History/Raw receipt 详细；Current/Facts 按 owner | 无当前执行结果；Windows Product smoke 未做；PARTIAL |
| L-02 重复启动 | `test_v2_collection_scheduler.py`、collection tasks、resident recovery | scheduler fake adapter + task/session reuse checks；不是完整 UI/API idempotency | admission/task 局部 | 缺同 generation/idempotency Product 场景；NOT VERIFIED |
| L-03 单源停止 | `test_v2_product_cross_source_managed_drain.py`、`test_v2_native_three_source_pause.py` | isolated Product child；MonkeyPatch fping/heartbeat，UDP Syslog，synthetic switch | tasks/sessions/admissions/history facts/Raw/Current 有快照 | 资源释放非 Windows 实机；PARTIAL |
| L-04 全局停止 | cross-source managed drain、persistent task drain | boundary matrix + terminal/drain assertions | 有 DRAIN/terminal evidence；未有真实进程/句柄 | Windows/真实 Electron NOT VERIFIED |
| L-05 排空超时 | `test_v2_persistent_collection_tasks.py`、cross-source drain | synthetic missing evidence / drain retry / `DRAIN_UNCONFIRMED` path | Raw/failure evidence protection 有断言 | 缺真实阻塞 Socket/process；PARTIAL |
| L-06 collector 异常退出 | `test_v2_collection_engine.py`、resident mixed recovery | fake adapter/sink failure and staged fixture fault; not real collector binary | Raw/task terminal 局部 | SIMULATION REQUIRED；NOT VERIFIED |
| L-07 Electron 异常退出 | `test_v2_native_three_source_pause.py`、`test_electron_runtime.py` | subprocess child/native writer test; not packaged Electron | isolated site evidence; no appData/process tree proof | REAL FIELD/WINDOWS REQUIRED；NOT VERIFIED |
| L-08 冷启动恢复 | `test_v2_resident_mixed_syslog_probe_recovery_gap.py`、`test_v2_online_mr_cold_round_recovery.py` | fixture `ProductRuntimeAdmission` and synthetic child; closed/interrupted/staged faults | journal, tasks, Raw/facts assertions | current pytest blocked; Windows cold launch absent；PARTIAL |
| L-09 多源并发 | `test_v2_product_cross_source_managed_drain.py`、latest native pause | isolated Product child with UDP and monkeypatched probes | four store snapshots and Raw paths in key cases | resource budget/socket/handle evidence not real；PARTIAL |
| L-10 单源失败其他继续 | cross-source missing evidence parameterization、persistent task failure tests | synthetic missing `syslog-facts`/dispatch evidence and task failures | failure evidence plus unaffected rows in selected cases | full UI and Current protection matrix missing；NOT VERIFIED |
| L-11 staged stop + writer kill | latest `test_v2_native_three_source_pause.py`、`test_v2_resident_mixed_syslog_probe_recovery_gap.py` | latest HEAD explicitly covers pause and explicit-stop, stage/revoke/recovery/fault combinations; native/fixture child, not Electron | strong isolated evidence assertions across tasks/sessions/admissions/history facts/current/Raw | Windows process-exit and current HEAD execution blocked；PARTIAL |

## 6. 测试资产分类结论

| 层级 | 资产 | 结论 |
|---|---|---|
| Unit | `test_online_mr_time_alignment.py`、`test_v2_collection_engine.py`、`test_v2_collection_scheduler.py`、identity reconciliation | 可证明局部算法/状态机；不能证明 Product 四库或现场；TEST ASSET |
| Isolated storage/Product | D31/D33、FIT-AP resources/DHCP replay、persistent collection tasks | 可证明合成输入的调用组合与证据绑定；不能证明真实协议/Windows；PRODUCT TEST ASSET |
| Native Windows control | `test_v2_dhcp_publication_recovery.py`、native pause/cross-source tests通过 `windows_control` | 设计目标包含 Windows 控制/进程退出；本轮 Linux 不可执行；BLOCKED |
| Electron contract | `tests/test_electron_runtime.py` 与 Electron workspace tests | 运行时合同资产；未作为本轮 W296 真实 Electron 验收；NOT VERIFIED |
| Golden/Field | `tests/golden` 当前没有本轮 MR/MESH/FIT-AP/Syslog G1 manifest | 需要 ROG/Dot 提供脱敏样本、hash、parser version、expected result；NOT VERIFIED |

## 7. 需要补齐的最小自动化集合

1. 时间：T-02 的三档偏差、T-04 的固定时区 parity、T-06/T-08 的跨来源 merge + cursor property tests。
2. 身份：F-02/F-07/F-08 的两设备同 IP、缺 predecessor、地址复用 Product fixture，四库/Raw receipt 全链断言。
3. 生命周期：L-06/L-07/L-09 的真实或受控 native child/Socket/进程树矩阵，明确 `DRAIN_UNCONFIRMED` 与资源释放。
4. Golden：每个业务建立 `manifest.json`，写明 input SHA256、来源、设备身份、时区、parser version、expected rows 和允许误差。
5. 执行：在项目 Windows venv/CI 中运行本报告列出的定向命令，并保存 stdout、平台、build ID 和 artifact 路径。
