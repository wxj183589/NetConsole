# W311–W312 测试覆盖矩阵

审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
当前结论：PARTIAL / NOT VERIFIED  
本文件把“源码存在、测试资产存在、测试实际执行、Product/Electron/Windows/Field 证据”分开记录。

## 当前执行环境

| 层级 | 本轮结果 | 证据 |
|---|---|---|
| CODE | VERIFIED（静态） | 已读取 Catalog 装配、scheduler、owner/runtime、Raw/History route 和测试路径 |
| UNIT | NOT VERIFIED | 当前环境 `python -m pytest --version` 失败：`No module named pytest`；未安装全局 pytest，也没有 worktree 内 venv |
| PRODUCT | NOT VERIFIED | 本轮未启动 Python Product API 或四库隔离实例 |
| ELECTRON | NOT VERIFIED | 未启动 Electron；`apps/desktop_renderer/node_modules`、`apps/desktop_electron/node_modules` 均不存在 |
| WINDOWS | BLOCKED | 当前环境不是 Windows，不能用 Linux 结果替代 |
| FIELD | NOT VERIFIED | 没有真实设备或经核证 Golden Dataset 执行 |

## 业务覆盖矩阵

状态字段说明：`CODE` 是源码静态路径；`UNIT ASSET` 是仓库中有对应测试文件；`EXECUTED` 只在本轮实际执行才成立。本轮没有把文件存在写成 PASS。

| 业务 | CODE 证据 | 已有测试资产（代表性） | 测试入口/Mock 情况 | 四库/Raw 断言 | 本轮执行 | 缺口 |
|---|---|---|---|---|---|---|
| AC 管理 / AC 光衰 | `v2_persistent_ac_resources.py`、`v2_persistent_ac_mesh_link.py`、`v2_product_runtime_ac_resources.py` | `tests/test_v2_persistent_catalog.py`、`tests/test_v2_ac_mesh_link_product.py`、`tests/test_ground_unattended_ac_reconciliation.py` | 以 Python route/service fixture 为主；是否全走 Electron Product 需单独运行 | 代码有 Task/Raw/History/Current exact checks；本轮未执行对账 | NOT VERIFIED | 需要 Product 入口、parent-child、失败保留 Current 的隔离四库执行 |
| FIT-AP 光衰 / 无线资源 | `v2_persistent_fit_ap_optical.py`、`v2_product_runtime_optical.py` | `tests/test_v2_persistent_fit_ap_optical.py`、`tests/test_v2_product_fit_ap_optical_managed_restart.py`、`tests/test_v2_fit_ap_dhcp_publication_recovery.py` | 有 repository/runtime fixture；不能据此替代真实 Product route | 有 Raw pair/receipt/Current/History 断言资产；本轮未执行 | NOT VERIFIED | B214/C193 主线未集成，需 cross-device same-IP/DHCP/recovery Product 证据 |
| 轨旁 AP 光衰 | `v2_persistent_trackside_ap.py`、trackside optical parent route | `tests/test_v2_persistent_trackside_ap.py`、`tests/test_trackside_ap_business_snapshot.py`、`tests/test_v2_trackside_fit_ap_publication_dispatch.py` | 主要是业务 snapshot/route 夹具；未运行 Windows/真实 parent child | 有 scope/Current verification 的代码断言；无本轮四库运行 | NOT VERIFIED | D194 未集成；需父子任务与地址代次重放 |
| 交换机 / LLDP | `v2_persistent_switch_lldp.py`、`v2_persistent_switch_ports.py`、runtime owners | `tests/test_v2_persistent_switch_ports.py`、`tests/test_v2_product_runtime_switch_lldp.py`、`tests/test_trackside_switch_adapter.py` | SSH/transport 多数为 mock/injected；未执行真实 SSH | 代码校验 receipt/History/Current；本轮未执行 | NOT VERIFIED | 需要 Product SSH 超时、LLDP address period、socket/session release |
| Syslog TCP/UDP | `v2_product_runtime_syslog.py`、`v2_syslog_history_replay.py` | `tests/test_v2_product_runtime_syslog.py`、`tests/test_v2_syslog_udp_transport.py`、`tests/test_ground_unattended_syslog_ingress_budget.py`、`apps/desktop_electron/scripts/integer-runtime-syslog.test.mjs` | Python listener/ingress tests and Electron script assets; no current run | 有 Raw/Facts/History lifecycle code; no current TCP+UDP Product close proof | NOT VERIFIED | 需要 dual-protocol bind/partial failure/stop/drain/socket handle evidence |
| Quick Ping | routes in `v2_persistent_catalog.py`、`run_catalog_collection` | `tests/test_v2_quick_ping_product.py`、`tests/test_v2_product_quick_ping_history_stage.py`、`tests/test_v2f_quick_ping_context.py`、`apps/desktop_electron/scripts/integer-runtime-quick-ping.test.mjs` | Product-like route tests plus script assets; not executed | history/raw route and task binding present; no current four-store run | NOT VERIFIED | 需要 duplicate start, single stop, `DRAIN_UNCONFIRMED`, multi-source resource release |
| Heartbeat | `v2_persistent_heartbeat.py`、`v2_product_runtime_heartbeat.py` | `tests/test_v2_product_runtime_heartbeat.py`、`tests/test_v2_persistent_heartbeat_routes.py`、`tests/test_windows_local_heartbeat_product_owner.py`、`tests/test_v2_product_heartbeat_history.py` | includes Windows-focused asset but not Windows execution | current/readback/facts/history code paths; no current Product run | NOT VERIFIED / WINDOWS BLOCKED | 需要 Windows fping/process tree/handle release and cold recovery |
| Online MR/MESH | `v2_persistent_mr_mesh_link.py`、`v2_product_runtime_mesh.py`、`v2_product_mesh_cycle.py` | `tests/test_v2_ac_mesh_link_product.py`、`tests/test_online_mr_session_lifecycle.py`、`tests/test_online_mr_stop_status.py`、`tests/test_v2c_mr_switch_history_capture.py` | service/runtime fixtures; cycle/SSH/Product execution not run | code has task/raw/history binding; current evidence absent | NOT VERIFIED | 需要 multi-source cycle, cancel/stop, session/generation and History replay |
| Offline MESH | `v2_local_mesh_log.py`、`v2_collection_engine.py` OFFLINE_REPLAY | `tests/test_v2_local_mesh_log.py`、`tests/test_mesh_log_archive_identity.py`、`tests/test_mesh_analysis_artifact_access.py`、`tests/test_rebuild_mesh_parsed_data.py` | local replay and parser fixtures; not Product replay execution | Raw/history/report path exists; Facts/Current replay continuity not executed | NOT VERIFIED | A188 exact-stop not integrated; need offline retry, raw retention and report/task reconciliation |
| AP 接入 / 无线事件 | `v2_ap_connection_history.py`、`v2_persistent_history_index.py`、`v2_wmesh_event_export.py`、Syslog parser | `tests/test_v2_syslog_radio_event.py`、`tests/test_v2_syslog_udp_transport.py`、`tests/test_v2_product_history_index_child.py` | parser/history fixtures, not an end-to-end listener-to-event Product run | code reader and history index exist; no current event evidence | NOT VERIFIED | need Raw receipt -> parsed event -> History/UI and TCP/UDP source continuity |

## 生命周期覆盖矩阵

| 场景 | 代码证据 | 测试资产 | 本轮状态 | 需要的正式证据 |
|---|---|---|---|---|
| 正常启动 | Catalog assembly, owner start, scheduler submit | multiple Product/runtime tests | NOT VERIFIED | Product API/Electron start with Task + Raw receipt |
| 重复启动 | scheduler duplicate job/device and owner admission guards | `tests/test_v2_collection_scheduler.py`, heartbeat/runtime tests | NOT VERIFIED | same launch duplicate request returns safe conflict and no second Raw |
| 单源停止 | owner `cancel_owned`, exact stop routes | runtime owner tests | NOT VERIFIED | one source stops; unrelated source remains active |
| 全局停止 | `v2_persistent_catalog.py` shutdown actions and child drain | Electron shutdown tests exist | NOT VERIFIED | process/socket/handle snapshot and positive drain |
| 排空超时 | `DRAIN_UNCONFIRMED`, parked device, recovery methods | scheduler/owner test assets | NOT VERIFIED | explicit timeout remains unconfirmed and is recoverable, not success |
| 采集器异常退出 | recovery modules and owner terminal proof | backend startup/shutdown/collector tests | NOT VERIFIED | abandoned task, Raw preservation, no Current overwrite |
| 冷启动恢复 | Catalog child/runtime recovery code | `tests/test_v2_product_runtime_*`, Electron reopen assets | NOT VERIFIED | restart real Product with isolated four stores and exact generation |
| 多源并发 | `max_active=2` runtime-shared and batch coordinators | Electron mesh/switch batch tests | NOT VERIFIED | two independent owners, no cross-stop and budget proof |
| 单源失败其他继续 | scheduler per job and owner terminal failure | selected unit assets | NOT VERIFIED | one FAILED task; another source completes and resource releases |

## 关键测试判断

1. 现有测试资产覆盖面广，但静态文件存在不等于已执行；本轮没有 pytest/Node dependency，因此不能写 PASS。
2. Python fixture 和 injected transport 不能替代正式 Product route；Electron script 不能替代 Windows 实机。
3. 需要 ROG 执行的最小优先序是：Syslog TCP/UDP lifecycle、FIT-AP same-IP/DHCP identity、offline MESH exact stop、AC/FIT-AP/switch/MR multi-source drain、冷启动恢复。
