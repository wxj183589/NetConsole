# W292｜测试覆盖矩阵

## 1. 基线与执行说明

- **基线**：`8442ee02e79c3e74e90f9ad80dd13af3877a318a`
- **分支**：`cw/w292-code-acceptance-traceability-latest`
- **测试命令**：本轮选定的 15 个领域 Python 测试文件已定位，但执行被环境阻断：`python -m pytest -q` 返回 `No module named pytest`。
- **未安装 pytest**：避免用临时依赖改变项目或把环境问题伪装成产品结果。
- **架构门禁**：workspace layout PASS；runtime paths PASS；Product architecture PASS。

矩阵中的“有测试文件”只表示测试资产存在；“TEST VERIFIED”只在有实际通过证据时使用。本轮没有新的 TEST VERIFIED 结果，既有源码中的测试资产仍按“已存在、未在本轮重跑”记录。

## 2. 状态矩阵

| 场景 / W290 ID | CODE VERIFIED | TEST 资产 | 本轮执行 | Fixture | SIMULATION REQUIRED | GOLDEN DATA REQUIRED | REAL FIELD REQUIRED | 结论与缺口 |
|---|---|---|---|---|---|---|---|---|
| AC 资源/光衰 `VF-AC-01` | 是：`RuntimeAcResourceOwner` -> `run_catalog_collection`；AC API/renderer 可定位 | `test_v2_product_ac_web.py`、`test_v2_product_fit_ap_discovery.py`、optical/managed-drain tests | BLOCKED：pytest 缺失 | H3C AC WLAN/LLDP/transceiver | 是：SSH/光衰/局点 | 是：带 Raw/Facts/Current/History 绑定 | 是：真实 AC/AP | API/owner/fixture 可追踪；四库 E2E 未验证 |
| FIT-AP DHCP/换机 `VF-FIT-AP-01` | 是：discovery/catalog writer/management address；身份与 DHCP 代次分离 | `test_fit_ap_identity_reconciliation.py`、`test_v2_fit_ap_retired_dhcp_replay.py`、`test_v2_product_fit_ap_discovery.py` | BLOCKED | AC FIT-AP/LLDP/transceiver fixtures | 是：lease/reuse/retirement | 是：现场换机 Golden | 是：DHCP/换机网络 | 最新主线已有 retirement/replay 增量；本轮未执行 |
| 交换机/LLDP `VF-SW-01` | 是：switch port/LLDP owners -> shared native finite SSH runner | `test_lldp_*`、`test_switch_vendor_sample.py`、collector lease、product switch tests | BLOCKED | Comware9/ZTE interface/LLDP/transceiver | 是：SSH timeout/LLDP variants | 是：已核证 neighbor/port sample | 是：设备 SSH/端口 | adapter 直连仅属传输层，运行时不绕过未实测 |
| 轨旁 AP `VF-TRACK-01` | PARTIAL：Product route/adapter/rows/tasks 有；完整 Raw 绑定未证明 | `test_trackside_ap_*`、`test_trackside_ap_business_*`、switch adapter | BLOCKED | 部分交换机/光衰 fixture | 是：轨旁拓扑/故障 | 是：轨旁 AP Golden | 是：轨旁设备 | 四库闭环缺证据 |
| Quick Ping `VF-PING-01` | 是：routes、Product batch、recovery、fping worker 可定位 | `test_ground_unattended_quick_ping*.py`、fping v5、Electron ping | BLOCKED | 无可替代网络 fixture | 是：网络响应/丢包/超时 | 是：跨周期/Raw sample | 是：真实网络 | subprocess 回收、stop/retry 未执行 |
| Heartbeat `VF-HEART-01` | PARTIAL：resident slot/Tasks/Facts/route 可定位 | `test_ground_unattended_heartbeat_*`、scheduler timing、persistent heartbeat | BLOCKED | 无现场 Golden | 是：resident lifecycle/故障 | 是：周期性核证结果 | 是：真实设备心跳 | 不是简单 finite job；跨启动未验证 |
| Syslog TCP/UDP `VF-SYSLOG-01` | 是：managed rolling Raw owner、TCP/UDP routes/transport | `test_integer_syslog_tcp_transport.py`、UDP spool、syslog ingress/config | BLOCKED | `h3c_mr_syslog_3cd.txt`（协议样本） | 是：burst/disconnect/TCP/UDP | 是：不可变日志与解析期望 | 是：真实 listener 流量 | listener 是管理 ingress 特例；资源关闭未实测 |
| MESH/MR 在线 `VF-MESH-01` | 是：native MR/MESH owners -> shared admission；online API | `test_online_mr_*`、`test_mesh_native_tasks.py`、mesh logs、AC mesh product | BLOCKED | 部分 MR/log samples | 是：SSH/session/raw lifecycle | 是：跨 session/generation | 是：真实 MR/MESH | 大日志、取消、断点恢复未验证 |
| MR raw 离线 `VF-MR-RAW-01` | PARTIAL：raw/parse/artifact/report routes 和 native parser 可定位 | online collection/native task/job、mesh log tests | BLOCKED | 部分 MR/syslog raw | 是：文件导入/重放 | 是：原始 bytes/hash/parser version | 是：现场原始日志 | 未证明 parse failure 保 Raw、重放稳定性 |
| 车辆质量 `VF-VEHICLE-01` | PARTIAL：cross-source API/renderer/History consumer 可定位 | vehicle quality/API/report/train contract | BLOCKED | 未确认完整多源 Golden | 是：多源乱序/缺失/多局点 | 是：同周期多源数据集 | 是：现场质量数据 | 统计与明细、证据一致性未测 |
| 无人值守 `VF-UNATTENDED-01` | PARTIAL：plan/status/start/pause/resume/stop/history/raw routes；child owners 可定位 | `test_ground_unattended_*`、managed drain/mixed plan | BLOCKED | local deterministic fixtures | 是：驻留/跨启动/部分失败/排空 | 是：父子任务代次链 | 是：长时间现场运行 | “使用统一任务体系”需运行时 trace |
| Job Center `VF-JOB-01` | PARTIAL：tasks/summary/detail/log/artifact/cancel API 与 Renderer 可定位 | `test_job_center.py`、`test_job_center_web_api.py`、cleanup/history | BLOCKED | 未确认标准 Job Golden | 是：多源任务生命周期 | 是：每类任务证据 manifest | 是：Product child/task history | 任务与 Raw/session/generation 绑定未全量核验 |

## 3. 证据不变量矩阵

| 不变量 | 源码静态证据 | 测试/fixture证据 | 需要的可执行验收 | 当前结论 |
|---|---|---|---|---|
| Raw 先于解析/投影 | Collection Engine 文档/实现、多个 owner 的 Raw receipt checks | Raw/parser tests 存在 | 注入 parser failure，读取 Raw/Facts/Current/History | CODE VERIFIED；NOT VERIFIED E2E |
| Raw 与 Task/Session/Generation 对齐 | AC/LLDP/MR/Syslog/Quick Ping 有 identity/provenance checks | 对应 owner/repository tests 存在 | 单次 Product child run 的四库查询和 receipt digest 比对 | PARTIAL |
| 解析失败不覆盖有效 Current | AC/LLDP 等有 rejection branches | failure/partial tests 存在 | 先成功 Current，再 parser fail，再比较 Current 版本 | PARTIAL；SIMULATION REQUIRED |
| History 可回到原始证据 | route/owner 中有 locator/digest/history validation | history tests 存在 | 从 Renderer History 打开 Raw 并核对 digest | PARTIAL；GOLDEN REQUIRED |
| 局部失败不误伤其它来源 | managed drain/mixed-plan code/tests | cross-source managed drain tests | 同时运行多源并注入单源失败 | PARTIAL；SIMULATION REQUIRED |
| 停止/排空释放资源 | scheduler/owner stop code存在 | lease/cleanup tests存在 | 进程、线程、socket、句柄采样前后对比 | NOT VERIFIED；REAL FIELD/Windows REQUIRED |
| 冷启动恢复不重复派发 | persistent catalog/resident state code存在；最新主线新增 staged three-source pause revocation recovery | mixed-plan/heartbeat/recovery tests存在，含 `test_v2_resident_mixed_syslog_probe_recovery_gap.py` | 强退后冷启动，比较 generation/task/Raw 唯一性，并执行 Quick Ping + Heartbeat + Syslog staged pause fault matrix | NOT VERIFIED；SIMULATION REQUIRED |
| DHCP 改址不改变整数身份 | FIT-AP discovery/replay/retirement code and tests | latest replay test exists but not run | lease reuse + device retirement + replacement scenario | CODE VERIFIED；TEST EXECUTION BLOCKED |

## 4. Mock-only / local-only 风险

以下资产可以证明局部逻辑，但不能单独证明 Product 现场闭环：

- parser/fixture tests：证明样本文本解析，不证明 SSH/listener/设备兼容性。
- repository/API tests：证明 DTO、分页或持久化分支，不证明 Electron Product child。
- owner tests：证明 admission/identity 规则，不证明真实网络和 Windows 资源回收。
- local deterministic Ground tests：不能替代长时间 resident、跨启动和现场多局点。
- Renderer tests：不能替代四库一致性、Raw 证据或真实设备。

## 5. 本轮可执行门禁结果

| 检查 | 结果 | 证据 |
|---|---|---|
| Workspace layout | PASS | `python -m scripts.check_workspace_layout` |
| Runtime paths | PASS | `python -m scripts.architecture.check_runtime_paths`，0 finding |
| Product architecture | PASS | `python -m scripts.architecture.check_product_architecture`，0 finding |
| 15 个领域 pytest 文件 | BLOCKED | 当前 Python 环境 `No module named pytest` |
| Electron / Windows | NOT VERIFIED | 本轮未启动真实 Electron/Windows |
| 真实设备 E2E | NOT VERIFIED | 无现场设备/Virtual Field Lab 执行证据 |
