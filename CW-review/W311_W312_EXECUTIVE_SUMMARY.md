# W311–W312 执行摘要

## 基线与交付状态

- 审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 审计期间主线：起止相同，未发生变化。
- 独立分支：`cw/w311-w312-collector-audit`
- 本轮性质：只读源码/分支/测试资产审计；没有生产代码修改。
- 当前报告提交前状态：报告文件将在本分支独立提交并推送；未合入 `nc-v2`。

## 五个核心问题的回答

### 1. 十类业务有多少真正接入统一采集体系？

从当前源码装配看，十类均有正式 Product 路由或读取入口，并且 AC、FIT-AP、交换机、MR/AC Mesh、Heartbeat、Quick Ping 等有限采集路线已经把共享 Catalog `CollectionScheduler` 传入 owner/runtime。Syslog 是 Catalog-owned 的 TCP/UDP 长驻 owner，Offline MESH 是受控 `OFFLINE_REPLAY` 路线。

但“真正接入”若要求 Product/Electron/Windows/Field 执行证据，则本轮 **0/10 可标 FULL**。十类均为 PARTIAL；原因是没有本轮运行证据，不是静态上已证明十类全部缺失。

### 2. 哪些业务仍有独立生命周期或旁路？

- **受控混合生命周期**：Syslog 自持站点级 listener/Raw owner，不是有限 scheduler ticket；需要单独验收，不能直接判为 BYPASS。
- **受控 continuation**：`ProductMeshCycle` 有后台周期线程，但每轮使用共享 scheduler 和 runtime coordinator，不是第二个 Scheduler。
- **测试/离线旁路**：多个 TEST/OFFLINE 模块直接构造 `CollectionEngine`，源码有 guard；本轮未做 package smoke，保留 P2 隔离复核项。
- **未发现已证实的正式 Product bypass**：不能把测试/历史工具的直接 Engine 实例误报为生产绕过。

### 3. 统一引擎是否具备统一启动、停止、排空、恢复和资源释放能力？

源码层面有这些能力的实现：scheduler admission、owner token、park/release、Raw-first、Task/Session/Generation binding、DRAIN_UNCONFIRMED、recovery 和 Catalog shutdown。结论为 **CODE VERIFIED / PRODUCT NOT VERIFIED**。尤其 Syslog TCP/UDP、Windows native SSH/fping、Electron abnormal exit、句柄释放尚未执行。

### 4. 最影响正式闭环的 P0/P1 是什么？

- P0：本次静态检查没有证实 P0；但由于没有 Product/Windows 执行，不能宣称生产无 P0。
- P1：缺少十类 Product/Electron/Windows 闭环证据。
- P1：Syslog 混合 listener 生命周期契约尚未以 Product 证据闭合。
- P1：A188、B214、C192/C193、D194、E211、F200 尚未被当前主线识别为集成；需 ROG 先集成复核。
- P1：生命周期异常矩阵在本轮未执行，现有测试资产不能替代执行结果。

### 5. ROG 下一步做什么，哪些不要重复？

先做主线 patch-equivalence 集成收口，然后在 Windows Product 隔离目录执行 Syslog dual-protocol、十类业务最小闭环、FIT-AP/LLDP/Offline MESH 关键回归和异常生命周期矩阵。不要新建第二套 Scheduler/Owner/Engine，也不要用静态测试文件、Linux、浏览器或旧分支结果代替 Product/Windows 证据。

## 已核对的主线集成状态

| 成果 | 结果 |
|---|---|
| A187 | `git cherry` 为 patch-equivalent，主线等价提交 `9d2b351...`；视为已在主线，不重复 |
| F199 | `git cherry` 为 patch-equivalent，主线有等价测试提交 `3b7374d...`；不重复 |
| A188 / B214 / C192 / C193 / D194 / E211 / F200 | 仍有未集成 `+` patch；不得把分支存在写成主线完成 |

## 当前证据等级

| 证据层级 | 结论 |
|---|---|
| CODE | 统一 Catalog 装配、shared scheduler、owner/runtime、Raw/Facts/Current/History 路径已静态核对 |
| UNIT | 测试资产已盘点；本轮未执行，pytest 环境 BLOCKED |
| PRODUCT | NOT VERIFIED |
| ELECTRON | NOT VERIFIED |
| WINDOWS | BLOCKED / NOT VERIFIED |
| FIELD / GOLDEN | NOT VERIFIED |

完整调用链和逐业务矩阵见 `W311_TEN_DOMAIN_OWNERSHIP_AUDIT.md`；统一引擎和资源边界见 `W312_UNIFIED_COLLECTION_ENGINE_AUDIT.md`；可执行任务见 `W311_W312_ROG_ACTION_ITEMS.md`。
