# W304 Gate A/B/C 独立复核

总体状态：**PARTIAL**
审计时间：2026-12-31 UTC
审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
审计分支：`cw/w301-w304-independent-audit`

## 1. 独立复核边界

本轮复核当前源码、正式验收文档和已登记的历史证据，重点核对“入口→Owner/Scheduler/CollectionEngine→执行→停止/恢复→四库”的证据是否闭合。没有运行 Electron、Windows、真实设备、VLAB 或长稳测试；没有把文档中的历史 PASS 重新标成当前执行 PASS。

当前文档中的范围差异必须保留：

- `docs/development/V2-Collection-Engine-Acceptance.md` 说明正式入口为 Electron `startSelectedV2Product`，经 Catalog child 启动单局点 Catalog scheduler，并列出各来源 Owner/持久化模块映射。
- `docs/development/V2-Four-Store-Acceptance.md` 记录 Gate B 在“公共四库门范围”内 PASS，同时明确 Electron GUI、真实设备、现场数据和长稳仍 NOT VERIFIED。
- `docs/development/V2-Takeover-Gaps.md` 记录 Gate A PARTIAL、Gate C PARTIAL；这些结论绑定文档内的历史 SHA/环境，不等价于本轮对当前主线的实跑。

## 2. 业务闭环矩阵

| 业务 | 正式入口/执行映射（源码或现有验收文档） | 停止/恢复证据 | 四库闭环证据 | 独立复核状态 |
|---|---|---|---|---|
| AC / FIT-AP 资源 | Electron Product → Catalog；`v2_product_runtime_ac_resources.py`、`v2_persistent_ac_resources.py`；光衰对应 `v2_product_runtime_optical.py`、`v2_persistent_fit_ap_optical.py` | Catalog owned close/drain/recover API 有代码映射；事件/地址代次恢复有历史定向证据 | 文档列出 Static/Tasks/Raw/Facts/Current/History 方向；真实设备与当前 Product run 未复核 | **PARTIAL** |
| 轨旁 AP / 光衰 | `v2_persistent_fit_ap_optical.py`、`v2_product_runtime_optical.py`；轨旁仓储与导出路径存在 | 地址周期和停止/恢复在历史分支/文档中有局部证据；D194 尚未进入当前主线 | Current/History/Raw 的代码/文档映射存在；Product 入口和现场数据未复核 | **PARTIAL** |
| 交换机端口 / LLDP | `v2_product_runtime_switch_ports.py`、`v2_persistent_switch_ports.py`、`v2_catalog_switch_collection_service.py` | Catalog 统一关闭/排空路径有实现；D194 地址周期修复尚未集成，D194 测试为 repository 级 | 文档列出 Raw/Facts/Current/History；本轮未实际读取四库结果 | **PARTIAL** |
| MESH / MR 在线 | `v2_product_runtime_mesh.py`、`v2_persistent_mr_mesh_link.py`；Electron Catalog 入口 | 统一 Catalog close/drain/recover 代码存在；MR 恢复证据仍绑定历史隔离运行 | MR link/online session/Raw/History 路径可定位；当前主线 Product 重放未执行 | **PARTIAL** |
| Syslog / WMESH | `v2_product_runtime_syslog.py`、`v2_integer_syslog_desktop.py`、ingress；WMESH parser 在 `wmesh_event_parser.py` | syslog runtime 有 stop 及收据/排空相关测试资产；本轮没有 Product/Windows run | Raw receipt、Facts/History 消费者和保存路径可定位；H3C Golden 对账缺失 | **PARTIAL** |
| Quick Ping | `v2_persistent_catalog.py`、`v2_product_quick_ping_batch.py`，由 Catalog owner 调度 | 文档记录混合停止/恢复和超时保护的历史证据；未在当前主线复跑 | Static 地址角色、Tasks、探针 Raw/Facts/History 有文档映射；真实设备未验证 | **PARTIAL** |
| Heartbeat | `v2_persistent_heartbeat.py`、`v2_product_runtime_heartbeat_batch.py` | Catalog 生命周期和排空契约有代码/测试映射；没有本轮 Product/Windows 运行证据 | Tasks、Raw/Facts/Current/History 方向已登记；真实多源并发未验证 | **PARTIAL** |
| 车辆通信质量 | 当前主线有 cross-source quality 代码；E211 role-window tip 不在当前主线 | 依赖来源任务/History 的状态；role-window 集成前不能证明完整恢复/分页 | History reader 可定位；E211 Product 端点当前不可从主线确认 | **BLOCKED / NOT VERIFIED** |
| 无人值守 / Job Center | Electron Product → Catalog；`v2_persistent_unattended.py`、计划/任务历史 API | 代码和文档有暂停、恢复、删除、排空未确认等状态；冷启动/强退只存在历史/隔离证据 | Tasks/Raw/History 关联有实现映射；当前主线 Product 重启未执行 | **PARTIAL** |
| Electron / Windows 整体入口 | `startSelectedV2Product`、Catalog child、`runCatalogSiteWindows` 及 packaged entry tests | 源码有 close/drain/reopen/recover 分支；没有当前基线 Windows GUI、DPI、安装升级和资源释放证据 | 数据目录和四库路径由运行时管理；实际制品 Build ID/运行目录未核对 | **NOT VERIFIED** |

## 3. Gate A：统一采集与生命周期

### 已有可审阅证据

1. 正式 Product 入口和 Catalog child 路径在 `V2-Collection-Engine-Acceptance.md` 中有明确描述。
2. Catalog shell 代码将多个 owner key（`quick_ping`、`heartbeat`、`syslog`、`fit_ap_optical`、`switch_lldp`、`switch_port_inventory`、`ac_fit_ap_resources`、`mr_mesh_link` 等）纳入 stopped/drain 状态判断，位置在 `apps/desktop_electron/scripts/persistent-catalog-switch.mjs`。
3. Desktop 类型和 shell 代码公开 stop/cancel/recover、`DRAINED`/`DRAIN_PENDING`/`unconfirmed` 等状态，说明生命周期语义不是单一成功布尔值。
4. 文档登记了容量、局部停采、监听冷启结清和混合来源定向测试等历史证据。

### 未闭环部分

- 没有在本轮从正式 Electron 入口启动当前 `9d2b351...`，逐来源观察 owner admission、Task/Session、Raw receipt、停止和恢复。
- 没有 Windows 进程/socket/句柄释放证据，也没有真实设备或跨局点长稳证据。
- 没有对每个来源提供当前主线同一 run id 的停止前后四库快照。

裁定：**PARTIAL**。代码/历史证据支持“存在统一生命周期路径”，但不支持当前主线 Gate A 产品验收 PASS。

## 4. Gate B：四库一致性

现有 `V2-Four-Store-Acceptance.md` 的结论是 **PASS（限定公共四库门范围）**，并列出 S01-S08 等场景；同一文档明确 Electron GUI、真实设备、现场数据和长稳仍 NOT VERIFIED。本轮没有重新执行这些场景，也没有把文档范围扩大。

因此本次独立裁定分两层：

| 范围 | 裁定 |
|---|---|
| 既有文档中声明的公共四库隔离门 | **DOCUMENTED PASS（范围受限）** |
| 当前主线本轮独立执行的四库 Product 闭环 | **NOT VERIFIED** |
| 真实设备/现场数据/Windows GUI/长稳 | **NOT VERIFIED** |

需要 ROG 保留每次运行的 Task/Session/Generation、Raw receipt、Facts parse result、Current mutation/protection、History index and replay evidence。仅有 schema 或 repository 单测不能替代该链路。

## 5. Gate C：V1 运行时隔离与正式制品

`docs/development/V2-V1-Runtime-Isolation-Acceptance.md` 的 Gate C 仍为 **PARTIAL**：受管源码路径下的旧服务/旧数据库/旧任务检查有 PASS 范围，但同源 Electron 实际运行、Windows GUI、V1 原始资产最终保全与现场切换未核实。

本轮没有修改该结论，原因是：

- 没有执行当前主线打包制品并核对 Electron/Backend build ID；
- 没有运行当前制品观察进程树、监听 socket、数据目录和旧入口拒绝；
- 没有核验现场 V1 停用签收、末次采写和归档恢复；
- 测试环境缺 pytest，且当前任务边界不允许用 Linux 代替 Windows。

裁定：**PARTIAL**；不能标记 Gate C PASS。

## 6. 测试执行与证据等级

本轮仅执行：

- 相关 Python parser 静态 `py_compile`：**VERIFIED**；
- `git diff --check`：**VERIFIED**；
- `python -m pytest --version`：**BLOCKED**，环境无 pytest。

未执行：pytest 测试集、Electron、Windows、Product API 四库运行、真实设备、VLAB、8/24/72 小时长稳。因此本报告中的业务状态是证据分级结果，不是测试通过率。

## 7. ROG 待办（按 Gate 拆分）

### Gate A

1. 用当前主线和明确 build ID 执行一条多源 Product run，保存同一 run 的 owner admission、Task/Session/Generation、Raw receipt、停止/排空/恢复记录。
2. 为每个来源证明单源失败不会误伤其他来源，并记录 socket/process/handle 释放。
3. 在 Windows Electron 中复核冷启动、暂停、恢复、强退和未确认排空。

### Gate B

1. 将限定范围的四库 PASS 证据绑定当前 SHA、数据目录、run id 和构建身份。
2. 对失败/恢复场景提供 Raw 保留、Facts 失败、Current 保护、History 可追溯的逐项对账。
3. 追加 Product 入口而非 repository-only 的验证。

### Gate C

1. 生成当前主线同源安装包/Portable，并核对 Renderer/Backend build ID。
2. 运行旧入口拒绝、旧服务/数据库不启动、V2 四库冷启动和数据目录隔离检查。
3. 完成 Windows GUI、安装升级、资源释放和 V1 历史资产保全签收。

## 8. 结论

**PARTIAL**：当前源码和已有文档支持部分统一入口、生命周期和四库实现，但独立当前主线 Product/Windows/VLAB 执行证据不足。Gate A、Gate C 不能升级；Gate B 只保留原文档限定范围内的 PASS，不等价于本轮独立验证或现场验收。
