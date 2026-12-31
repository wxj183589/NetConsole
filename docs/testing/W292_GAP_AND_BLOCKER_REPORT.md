# W292｜缺口与阻塞报告

## 1. 基线、范围和总体结论

- **仓库**：`wxj183589/NetConsole`
- **最新 `nc-v2`**：`8442ee02e79c3e74e90f9ad80dd13af3877a318a`
- **分支**：`cw/w292-code-acceptance-traceability-latest`
- **审计类型**：只读代码/测试/fixture traceability；未改生产代码。
- **总体状态**：**PARTIAL**。

代码入口、Product owner、API、Renderer 和测试资产大多可定位；但没有 Virtual Field Lab、不可变 Golden Dataset、实际 Product child trace、故障注入、Windows 或真实现场执行证据。因此本报告不把“代码存在”或“测试文件存在”升级为“端到端通过”。

最新主线增量 `fix(ground): recover staged three-source pause revocation` 已加强 Quick Ping + Heartbeat + Syslog mixed probe 的 staged pause/cold recovery 证据和故障矩阵；本轮仍未执行 pytest 或 Product child，因此该增量只能提升 CODE/TEST-asset 证据，不能标记运行时验收通过。

## 2. 可直接拆分的缺口

| ID | 状态 | 缺口/证据 | 影响 | 建议责任与下一步 |
|---|---|---|---|---|
| G-01 | BLOCKED | 当前环境没有 `pytest`（`No module named pytest`），15 个选定领域测试未能运行 | 无法给出本轮 TEST VERIFIED | 维护/ROG：在声明的项目环境中安装锁定依赖并重跑同一命令；不要修改业务代码绕过 |
| G-02 | NOT VERIFIED | 没有一条完整 `Product child -> API -> owner -> scheduler -> adapter -> Raw -> Facts/Current/Tasks/History -> Renderer` 的真实执行 trace | 不能证明 Product 接管，而只能证明静态链路 | ROG：Virtual Field Lab 中采集 run id、task/session/generation、raw locator、history id 并导出证据 |
| G-03 | SIMULATION REQUIRED | 12 个 W290 场景均缺协议模拟器/虚拟局点的可复执行入口 | 无法重复验证设备、listener、计划和故障场景 | ROG：按 W290 场景 ID 创建 Virtual Field Lab fixtures；CW 可复核结果 |
| G-04 | GOLDEN DATA REQUIRED | W291 要求 G0/G1/G2 manifest、原始 bytes/hash、parser version、expected JSON；当前没有一套全业务已核证集 | 解析正确性和历史回放不可作为产品证据 | ROG/CW：先登记不可变样本，再批准 expected；未核证样本只能是 fixture |
| G-05 | REAL FIELD REQUIRED | AC/FIT-AP DHCP、交换机 SSH/LLDP、轨旁 AP、MR/MESH、Syslog 网络、Ping/Heartbeat 均无现场执行记录 | 不能宣称真实设备兼容性 | ROG：Windows + 真实设备/现场网络验收；CW审查证据 |
| G-06 | NOT VERIFIED | formal Product 不显式使用旧 `OnlineMrApplicationService` 的静态证据存在，但 `backend/api/main.py`、`electron_runtime.py` 仍保留旧 API/runtime 消费者 | 仍需证明打包 Product child 不被动态/间接导入污染 | ROG：执行 packaged import graph / frozen Product child smoke test；若只属非 Product 资产，保留隔离证明 |
| G-07 | NOT VERIFIED | `ProductRuntimeSyslog` 是 managed rolling ingress 特例，具有 socket/thread；未采集 listener 关闭、Raw flush、任务停止证据 | listener 可能与有限任务生命周期产生边界风险 | ROG：TCP/UDP burst、断连、stop/drain、重启测试；核对 Raw/Facts/History |
| G-08 | NOT VERIFIED | Heartbeat 是 resident per-slot owner，不是简单 finite Scheduler job | 不能仅凭 finite owner 规则证明跨启动和排空正确 | ROG：resident start/pause/stop/crash/restart 场景；提供 slot/task/history 证据 |
| G-09 | NOT VERIFIED | Quick Ping 使用受控 fping subprocess/reader thread；源码有 recovery/admission 逻辑，但未进行进程释放和网络错误执行 | 可能存在 stop/retry/强退资源问题，尚无运行证据 | ROG：有限网络模拟、stop/cancel/retry、子进程/句柄采样 |
| G-10 | NOT VERIFIED | 车辆通信质量存在 API/Renderer/测试资产，但未有多来源同周期 Golden | 统计与明细、缺源和证据关联不能验收 | ROG/CW：建立 AC/MR/Syslog/Heartbeat/Quick Ping 同周期 Golden，核对 Raw/Facts/History |
| G-11 | NOT VERIFIED | 轨旁 AP、Job Center、部分 Vehicle Quality 只有局部 fixture/临时测试状态，未确认标准 manifest | 业务闭环无法重复执行 | CW/ROG：将现有 samples 分级 G0/G1，补齐 expected 和 receipt linkage |
| G-12 | NOT VERIFIED | Electron、Windows DPI、安装/升级、句柄/Socket 释放本轮未执行 | Linux/静态检查不能代替桌面验收 | ROG：Windows 实机验收；CW 只审查报告、SHA、Build ID 和失败分类 |
| G-13 | NOT VERIFIED | API/owner/Renderer 测试存在，但没有统一标记哪些仅 mock/local | 可能把局部绿灯误当 Product E2E | 测试治理：在 W292 matrix/CI 中区分 unit/contract/Product-sim/Golden/field |
| G-14 | NOT VERIFIED | host session 直接使用 `ConnectHandler`/socket，虽由上游 owner 静态追到 shared runner | 仅静态图不能证明无第二套 admission/并发预算 | ROG：运行时记录 scheduler admission id、native SSH reservation、owner lifecycle |

## 3. 场景级未完成事项

### AC / FIT-AP

- 需要一次 Product child 真实运行，记录整数设备身份、site、DHCP address generation、Raw receipt、Facts、Current、History。
- 需要 DHCP address reuse、retire、replacement 的虚拟场景和现场确认。
- 最新主线已经增加 `test_v2_fit_ap_retired_dhcp_replay.py` 及 publication recovery；这提升了代码证据，但本轮 pytest 被阻塞，不能标记 TEST VERIFIED。

### 交换机 / LLDP / 轨旁 AP

- 需要 SSH timeout、命令部分输出、LLDP 邻居变化、端口/光模块异常的模拟场景。
- 需要证明一个来源失败时其它来源继续，且 Current 不被失败结果覆盖。
- 轨旁 AP 的 Product 业务 rows/tasks 与 switch adapter 已可定位，但完整四库/raw link 尚未验证。

### Quick Ping / Heartbeat / Syslog

- 需要受控的网络层模拟；不能用 parser fixture 代替真实 socket/subprocess 生命周期。
- 需要 stop、cancel、drain、crash、cold-start 证据，包括 PID、socket、thread、file handle 前后采样。
- Syslog listener 和 Heartbeat resident runtime 是特殊生命周期，必须单独验收，不要套用普通 finite SSH 结论。

### MESH / MR

- 需要在线 session 与 MR raw parse 的分离验收。
- 需要证明离线 parse 不创建第二套采集任务，解析失败保留 Raw，重放不改变原始 bytes。
- 需要 packaged Product child import check，排除旧 `OnlineMrApplicationService`/`electron_runtime` 被正式运行时动态带入。

### 车辆通信质量 / 无人值守 / Job Center

- 车辆质量需要同一采集周期、多来源、缺失、乱序、重复和多局点数据集。
- 无人值守需要 plan generation、parent/child task、run/session、Raw/History 在暂停、恢复、强退、冷启动后的连续性。
- Job Center 需要对每类任务核对 task -> session/generation -> Raw -> History，不能只检查任务列表能显示。

## 4. ROG 可直接拆出的执行任务

1. **VFL-01**：建立 12 个 W290 场景的虚拟局点、设备身份和协议入口；所有场景输出 site/device/task/session/generation。
2. **VFL-02**：为每次 collection 输出 scheduler admission、owner、adapter、Raw receipt、parser result、Current/History locator。
3. **VFL-03**：实现四库观察器/证据导出，不修改公共事务契约；输出可供 CW 复核的 JSON manifest。
4. **FAIL-01**：故障注入 parser failure、Raw write failure、SQLite lock、SSH timeout、listener burst、collector exit，并验证 Raw/Current/History 预期。
5. **FAIL-02**：执行 single-source failure / other-source-continues、global stop、drain-unconfirmed、Electron crash、cold-start recovery。
6. **GOLD-01**：按 W291 建立 G0/G1/G2 manifest、hash、parser version、expected output 和允许误差。
7. **MR-01**：运行 packaged Product child import graph / frozen build smoke test，证明旧 MR runtime 不是正式 Product consumer。
8. **WIN-01**：Windows Product child、DPI、安装升级、进程/Socket/句柄释放、8/24/72 小时证据；Linux 结果不能替代。
9. **CI-01**：恢复项目声明的 Python/Node 测试环境，重跑本报告列出的定向测试并保留命令、环境、commit、结果。

## 5. 当前可确认的正面证据

- Product entry 与 persistent child 入口可定位，架构门禁 PASS。
- AC、switch/LLDP、MR/MESH 主要有限 owner 静态调用共享 admission/scheduler。
- FIT-AP 主线已经出现 DHCP retirement/replay 与 interrupted publication recovery 增量。
- Raw-first、证据一致性和不可信 Current 拒绝逻辑在多个 owner 中可定位。
- Renderer/API/test/fixture 资产覆盖了 12 个场景的主要表面。

这些是 **CODE VERIFIED / PARTIAL** 证据，不是 Windows、真实设备或端到端 PASS。

## 6. 本轮验证状态

- **源码映射**：PARTIAL（已形成逐场景 traceability，运行时证据缺失）。
- **测试覆盖盘点**：PARTIAL（测试资产已定位，pytest 环境 BLOCKED）。
- **架构门禁**：PASS（3 项本地只读检查）。
- **Virtual Field Lab**：NOT VERIFIED / SIMULATION REQUIRED。
- **Golden Dataset**：NOT VERIFIED / GOLDEN DATA REQUIRED。
- **Windows/真实现场**：NOT VERIFIED / REAL FIELD REQUIRED。
