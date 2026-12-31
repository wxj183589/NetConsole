# W318｜V2 产品验收总矩阵

## 1. 基线和证据规则

- 当前结束审计基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`；起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`。`9d2b..4e326` 增量已单独回读，以下结论绑定结束 SHA。
- 任何历史报告中的 SHA、测试数字、Windows 结果只绑定其原始 SHA/环境；不能自动升级为当前主线证据。
- 本文件汇总 W290–W304、W311–W313、仓库内 Gate 文档及可读取的 Dot D08–D16 设计资料。没有在当前工作区找到独立的 Dot D08–D16 “执行结果报告”；仓库内同名 D08–D16 文档只能作为设计/局部证据，不能写成现场验收。
- `CODE`、`TEST`、`PRODUCT`、`WINDOWS`、`ELECTRON`、`GOLDEN`、`FIELD` 是互不替代的层级。

状态定义：

- `VERIFIED`：对应层级有当前 SHA/实际环境的可复核证据。
- `PARTIAL`：有局部证据，但覆盖面或边界不完整。
- `NOT VERIFIED`：源码/历史文档可能存在，当前层级没有足够执行证据。
- `BLOCKED`：有明确环境/权限/输入阻断。

## 2. 十类业务主矩阵

W313 在当前基线严格口径下将十类业务全部判为 `PARTIAL`，`FULL=0`；本矩阵沿用该结论，不把共享 Scheduler、路由或单元测试单独视为完整接管。

### 增量回读（`9d2b..4e326`）

- H3C Syslog：`4e326890e` 增加 RFC3164 H3C 四位年份/hostname 识别、Raw-proven historical Facts 保留及对应 parser/Product/history tests；这是重要的 CODE/TEST 增强，但未证明 9,693 条 Golden 全量、Electron 或 Windows Product 通过。
- FIT-AP：`1db9395`、`8f9d4b7` 增加注册 MAC 身份核验和跨设备同 IP 历史回放测试；增强同 IP 隔离证据，但未改变当前 `devices.kind='fit_ap'` 的 Static 实体结构。
- 轨旁/离线/车辆：`9e222cf`、`be6704d`、`38ce558` 增加地址代次、离线停止和角色窗口能力；不等于十类当前 Product 生命周期已完成。
- 集成关系：`git cherry FETCH_HEAD` 显示 A187、A188、B214、C192、C193 的原分支提交均有 patch-equivalent；D194 还有 2 个分支提交、E211 还有 2 个、F200 还有 3 个 `+` 提交。原提交 SHA 不应写成 MERGED；F200 当前主线是“功能子集/等价修复已进入，完整分支未核定”。

| 业务 | CODE | TEST | PRODUCT | WINDOWS | ELECTRON | GOLDEN | FIELD | 主要证据/缺口 |
|---|---|---|---|---|---|---|---|---|
| AC 管理/光衰 | VERIFIED（路由、Owner、Current/History代码） | PARTIAL | NOT VERIFIED（当前基线未重跑） | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_persistent_ac_resources.py`、AC runtime；需当前 Product 对账 |
| FIT-AP 光衰/无线 | PARTIAL（专用资源表/路由，但身份混合） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_persistent_fit_ap_optical.py`、`v2_persistent_fit_ap_resources.py`；W314 独立实体未落地 |
| 交换机/LLDP | VERIFIED（有限 Owner/Raw/History路径） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_persistent_switch_lldp.py`、`v2_persistent_switch_ports.py`；D194未集成状态需复核 |
| 轨旁 AP 光衰 | PARTIAL（父子入口和证据读取） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_persistent_trackside_ap.py`；父子停止/代次需执行 |
| MESH/MR 在线 | VERIFIED（代码路径） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | PARTIAL | NOT VERIFIED | `v2_product_runtime_mesh.py`、MR services；真实轮次/异常退出未证 |
| MESH/MR 离线 | PARTIAL（离线 replay/分析路径） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | PARTIAL | NOT VERIFIED | `v2_local_mesh_log.py`；不能用 parser 通过替代 Product 回放 |
| Syslog TCP/UDP | PARTIAL（Catalog-owned 长驻 owner） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_product_runtime_syslog.py`；双监听、Electron退出、句柄释放未当前复验 |
| Quick Ping | VERIFIED（Product route/admission代码） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_persistent_catalog.py`、runtime quick ping；真实设备/Windows未证 |
| Heartbeat | VERIFIED（Product route/batch代码） | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | `v2_persistent_heartbeat.py`；真实 fping/窗口释放未证 |
| 其他有限 SSH/Telnet | PARTIAL | PARTIAL | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED | 共享 admission 存在，不等于每个业务闭环完成 |

## 3. 按证据层级的汇总

### CODE

当前代码可确认：Electron → persistent Catalog → shared `CollectionScheduler` 的主装配；多个 runtime 使用 Tasks/Session/Generation、Raw receipt、Facts/Current/History 保护。当前 Static 仍把 FIT-AP 作为 `devices.kind='fit_ap'`，所以 FIT-AP 的目标数据边界不是 CODE VERIFIED。

### TEST

仓库有大量 Python/Renderer/Electron 测试和历史 Gate 记录。W313 明确没有在当前 SHA 执行本轮十类 Product 矩阵，当前不能把“测试文件存在”写成 TEST VERIFIED。历史 Gate B 文档曾在其原 SHA/Windows 隔离环境报告代表性四库场景 PASS；它不等于当前 SHA 的全域 Product 测试。

### PRODUCT

正式路由和 Product runtime 代码存在，但当前审计没有重新启动正式 Product、写入隔离四库并完成十类对账。因此整体 `NOT VERIFIED`，不是 `PASS`。

### WINDOWS / ELECTRON

历史文档有若干受管 Windows 子进程、Electron contract 或隔离 Product 结果；当前基线没有同源安装包、原生窗口、DPI、异常退出、句柄/Socket 快照的本轮证据。整体 `NOT VERIFIED`。

### GOLDEN / FIELD

W290/W291/W296–W300 已定义虚拟现场、Golden 和故障验收标准；W292–W295/W313 仍把真实 Golden/现场作为缺口。仓库内 D08–D16 是局部设计/历史证据，未构成当前十类真实现场核证。整体 `PARTIAL`（规范存在）/`NOT VERIFIED`（执行结果）。

## 4. 已有成果分层

| 成果 | 当前审计处理 |
|---|---|
| A187/F199 | W313 记录为主线存在 patch-equivalent；原始提交未重跑，标 `INTEGRATED (equivalent), not VERIFIED this round` |
| A188/B214/C192/C193/D194/E211/F200 | W313 记录为未进入当时主线/未核实集成；当前仍需 `git cherry`/精确 SHA 复核，不能当作已集成 |
| Gate B 四库报告 | 原报告在指定历史 SHA/Windows 隔离环境为 PASS；当前 SHA/Product/现场不自动继承 |
| Gate A 统一采集 | 仓库报告为 PARTIAL；当前十类执行、Syslog长驻、Windows/Electron资源仍缺 |
| Gate C V1隔离 | 仓库报告为 PARTIAL；同源制品、Backend build identity、Windows GUI、V1实物保全/现场停用未闭合 |
| W290–W304 | 以规范、追踪矩阵和测试资产为主；不能扩大为现场通过 |
| Dot D08–D16 | 仅能引用仓库同名设计文档；未找到独立 Dot 执行报告，状态 `NOT VERIFIED` |

