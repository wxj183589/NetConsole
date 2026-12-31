# W318｜V2 Gate A/B/C 状态更新

结束审计基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`；起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`。增量提交已回读。

## Gate A：统一采集与生命周期

**当前结论：`PARTIAL`。**

支持 `CODE` 的事实：

- `src/netconsole/backend/v2_persistent_catalog.py` 组装局点 Catalog 和共享 `collection_scheduler`；
- `src/netconsole/backend/v2_persistent_collection_admission.py` 有 admission、预算、重复派发保护、park/release；
- `src/netconsole/core/v2_collection_engine.py` 有有界采集、Raw receipt 和 offline/live 模式区分；
- runtime owner 有 stop/drain/recovery 和 Task/Session/Generation 绑定。

未闭合：

1. 十类业务当前 SHA 的 Product 闭环未统一执行；
2. Syslog TCP/UDP 是 Catalog-owned 长驻混合 owner，需要单独证明同一 lifecycle、部分 bind 失败和真实资源释放；
3. Electron 异常退出、冷启动、Windows 进程/socket/句柄释放缺当前证据；
4. FIT-AP 身份/地址最终契约未冻结；
5. A188/B214/C192/C193/D194/E211/F200 的当前主线集成状态不能仅凭旧报告带过。

**Gate A 退出条件**：每类业务至少一个当前主线 Product 场景，包含 Tasks→Raw→Facts→Current/History 对账、单源停止、全局停止/排空、异常恢复和资源快照；Syslog 需 TCP/UDP 双协议；另需 Electron/Windows 证据。

## Gate B：四库一致性

**历史代表性报告：`PASS`（仅绑定原报告 SHA/Windows 隔离环境）；当前主线综合状态：`PARTIAL / NOT VERIFIED`。**

历史 `docs/development/V2-Four-Store-Acceptance.md` 报告了 S01–S08、Raw receipt、Tasks/History、SQLite lock、FIT-AP故障和独立 Syslog Backend 写失败冷启等代表场景。但它明确排除了 Electron GUI、真实设备、现场数据和长稳，且不是当前 `9d2b...` 的本轮复跑。

当前必须补：

- 新独立 FIT-AP Schema 的四库身份对账；
- 跨文件引用的一致性校验/repair 契约；
- 当前主线的 Product cold start、Raw/Facts/Current/History replay；
- AP 改 IP、同 IP 不同 AP、换机、退役的独立实体测试。

## Gate C：V1 运行隔离和正式产品运行

**当前结论：`PARTIAL`。**

仓库 `docs/development/V2-V1-Runtime-Isolation-Acceptance.md` 明确记录：正式入口、受管调用、旧入口拒绝、构建隔离有定向证据，但同源正式制品、实际 Backend build identity、Windows GUI、V1 实物保全和现场停用未闭合。历史报告中的 `W247/W251` 只关闭了部分旧消费者切片，不能推导所有旧运行入口退役。

## 结束 SHA 增量影响

`4e326890e` 的 H3C parser/history 修复和 `8f9d4b7`/`1db9395` 的 FIT-AP 回放/身份测试增强了 Gate B 的局部 CODE/TEST 证据，但没有增加当前 SHA 的 Electron/Windows/Field 证据，也没有改变三门的总体状态。

## Gate 交叉依赖

```text
FIT_AP independent schema decision
        ↓
Gate B identity/replay evidence
        ↓
Gate A ten-domain Product lifecycle
        ↓
Gate C same-build Electron/Windows isolation
        ↓
Field/GOLDEN sign-off
```

