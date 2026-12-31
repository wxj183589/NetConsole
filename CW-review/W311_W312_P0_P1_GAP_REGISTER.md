# W311–W312 P0/P1 缺口登记

审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
登记原则：只登记能由当前源码/分支/环境证据支持的问题；“没有执行证据”标为 NOT VERIFIED，不把它推断成已经失败。

## P0

| ID | 状态 | 结论 |
|---|---|---|
| P0-无 | VERIFIED（未发现） | 本轮静态审计没有发现足以证明正式 Product 必然无法启动、数据必然丢失或统一 Scheduler 已被正式业务绕过的 P0 代码缺陷。由于没有 Product/Windows/现场执行，这不等同于生产无 P0。 |

## P1

### P1-01：十类业务没有当前 Product/Electron/Windows 闭环执行证据

- **状态**：NOT VERIFIED。
- **证据**：正式装配在 `src/netconsole/backend/v2_persistent_catalog.py:728-860,1339-1383`；有限调度在 `src/netconsole/backend/v2_persistent_collection_admission.py:68-216`；本轮未启动 Product、Electron 或 Windows。
- **可复现条件**：在本审计环境执行 `python -m pytest --version` 即因缺少 pytest 阻断；无 renderer/electron `node_modules`，无法启动相应入口。
- **缺失测试**：每类至少一条 Product route -> Tasks/Raw/Facts/Current/History 对账；Windows 需记录进程、socket、句柄释放。
- **影响**：不能把代码接入判为正式接管；资源释放、取消、恢复仍未证明。
- **修复/行动边界**：不是立即生产修复；ROG 组织隔离四库 Product/Electron/Windows 验收，CW 复核证据。
- **公共契约**：需要四库、Task/Session/Generation、runtime 生命周期协同；不建议 CW 建第二套实现。

### P1-02：Syslog TCP/UDP 是共享 Catalog 外的长驻资源形态，生命周期契约尚未用 Product 证据闭合

- **状态**：PARTIAL / NOT VERIFIED。
- **证据**：`src/netconsole/backend/v2_product_runtime_syslog.py:36-57,388-443`；`ProductRuntimeSyslog` 自持 owner/held/listener run，`stop()` 在 `shutdown_resources_released` 后释放资源；正式路由在 `v2_persistent_catalog.py:2063-2150`。
- **可复现条件**：启动同一站点 TCP+UDP listener，分别触发 TCP-only bind failure、UDP-only bind failure、正常 stop、全局 shutdown、retry-missing；本轮未执行。
- **缺失测试**：双协议部分绑定；stop 后 socket/线程/文件句柄为零；Raw close/Facts promotion/History close 的顺序；与有限 scheduler 并发时预算和全局 stop 行为。
- **影响**：不能确认 Syslog 与有限采集在停止/排空时具有同等产品语义；可能影响 AP 事件、WMESH 事件和历史证据连续性。
- **建议边界**：保留现有 `ProductRuntimeSyslog`，由 ROG 定义/执行混合资源验收契约；不要另建 Scheduler。
- **公共契约**：Collection admission、Raw writer、Catalog shutdown ordering。

### P1-03：核心修复分支尚未进入主线，当前主线接管结论存在已知功能缺口风险

- **状态**：VERIFIED（集成状态）/ PARTIAL（产品能力）。
- **证据**：`git cherry origin/nc-v2 origin/<branch>`：A187、F199 为 patch-equivalent 已在主线；A188、B214、C192/C193、D194、E211、F200 仍有 `+` patch，未被主线识别为等价提交。
- **具体范围**：A188 offline MESH exact stop；B214 FIT-AP same-IP isolation；C192/C193 identity/current MAC；D194 trackside LLDP address period；E211 vehicle role window；F200 H3C year parser/Facts replay。
- **缺失测试**：在集成后的主线上重新执行对应 Product/四库/Golden 测试；旧分支结果不得冒充主线结果。
- **影响**：W311 的十类 FULL 判定不能成立，尤其 FIT-AP、轨旁 LLDP、Offline MESH、Syslog 解析。
- **建议**：ROG 先完成 cherry-pick/等价集成审查，解决冲突后再安排主线回归；CW 只复核。
- **公共契约**：可能涉及身份、Raw/Facts/History、地址代次和解析器；由 ROG 统一处理。

### P1-04：生命周期异常场景没有本轮可执行的当前主线测试结果

- **状态**：NOT VERIFIED。
- **证据**：测试资产存在（`tests/test_v2_collection_scheduler.py`、`tests/test_v2_product_runtime_heartbeat.py`、`apps/desktop_electron/tests/mesh-batch.test.ts` 等），但本轮没有 pytest、Electron 或 Windows 运行。
- **缺失场景**：重复启动、单源停止不误伤、排空超时保持 `DRAIN_UNCONFIRMED`、writer 强退、冷启动 recovery、多源并行、单源失败继续。
- **影响**：不能证明 scheduler/owner/recovery 的组合行为；不能将 `STOP_REQUESTED`/`DRAIN_UNCONFIRMED` 当成功。
- **建议**：ROG 在可执行环境按场景运行 W298–W300 与当前主线测试；输出真实 Task/Raw/Facts/Current/History 证据。
- **公共契约**：Scheduler/Owner/four-store；CW 不修改。

## P2 / 维护风险

### P2-01：测试/离线模块直接构造 `CollectionEngine`，打包隔离尚未复核

- **状态**：PARTIAL。
- **证据**：`rg 'CollectionEngine(' src/netconsole` 找到 `heartbeat_v2.py`、`quick_ping_v2.py`、`mesh_link_v2.py`、`v2_switch_history.py`、`switch_lldp_v2.py`、`electron_loopback_syslog.py`、`v2_ground_wiring.py`、两个 OFFLINE_REPLAY 工具；多处有 TEST/runtime/data-root guard。
- **风险**：若 Product packaging 或动态 import 误带入，可能重新引入旧/测试生命周期；本轮未执行 bundle allow/deny 或 Windows package smoke。
- **建议**：仅做静态 Product import graph + package smoke；保留有价值的离线解析和历史转换能力。

### P2-02：Catalog 注释显示 finite owner 仍有 legacy exclusive barrier

- **状态**：CODE VERIFIED / 架构债务。
- **证据**：`v2_persistent_collection_admission.py:71-74` 明确未转换 finite owner 保留 exclusive scheduler barrier。
- **影响**：可能限制并发和让不同 owner 的生命周期表现不一致，但本轮没有性能或正确性失败证据。
- **建议**：ROG 结合 A–F 计划逐 owner 解除或保留 barrier；不要在 CW 审计分支中重做 scheduler。

## 不应登记为缺陷的事项

- `ProductMeshCycle` 的 continuation thread 本身不是第二个 Scheduler；它通过共享 scheduler 进行每轮有限调度，需运行证据而非静态定性为 bypass。
- 测试环境缺少 pytest/node_modules 是当前环境阻断，不是项目依赖缺陷；本轮不创建 venv、不改依赖。
- A187/F199 分支 tip 不是主线祖先，但 `git cherry` 显示 patch-equivalent；不能误报为未集成。
