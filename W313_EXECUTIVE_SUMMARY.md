# W313 执行摘要

## 基线

- 当前远端 `nc-v2`：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 本地审计 HEAD：同一 SHA
- 历史参考 `be6704d...`：不是当前远端 HEAD；其包含的后续 patch 没有被 `origin/nc-v2` 指向
- 审计分支：`cw/w313-latest-mainline-audit`
- 本轮：只读审计，无生产代码、测试、数据库或四库契约修改

## 结论

### 已进入当前主线

- A187：原始提交未合并，但 `git cherry` 证明三源显式停止冷恢复已有 patch-equivalent；主线生产等价提交为 `9d2b351...`。
- F199：原始提交未合并，但已有 patch-equivalent 测试/行为；主线相关测试提交为 `3b7374d...`。

这两项属于 **INTEGRATED（等价 patch）**，本轮没有重新执行，因此不是 VERIFIED。

### 仍未进入当前主线

A188、B214、C192、C193、D194、E211、F200 的 `git cherry` 仍为 `+` patch，属于 **PUSHED / 未 INTEGRATED**。不能用 `be6704d...` 或各自分支 tip 代替主线状态。

### F200 当前主线真实问题

当前主线 RFC3164 H3C 年份报文：

```text
<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready
```

会解析为 `hostname=2026`、`app_name=DOT-HOST %%10WMESH/5/MESH_LINKUP`。F200 的年份/hostname/旧 Facts 兼容改动尚未进入主线。RFC5424 通用路径和 WMESH parser 代码存在，但不能据此宣称 H3C 全链路已通过。

没有在仓库中找到 9,693 条真实报文的最终复测结果；14/14 G0 不能扩大为全量通过。

## 十类业务接管程度

当前十类业务均能找到正式 Product 路由或读取入口，多数有限采集 route 已传入同一个 Catalog `CollectionScheduler`。但严格 FULL 要求当前主线的 Product/四库/生命周期执行证据，本轮没有执行这些环境，因此：

| 结论 | 数量 |
|---|---:|
| FULL | 0 |
| PARTIAL | 10 |
| NOT IMPLEMENTED | 0（本轮未确认有正式业务完全缺失） |
| NOT VERIFIED/BLOCKED 子项 | 见各业务生命周期与 Windows/Electron 证据栏 |

Syslog TCP/UDP 是 Catalog-owned 的长驻混合 owner，不等于 Scheduler bypass，但需要独立 listener/drain/资源释放验收。`ProductMeshCycle` 是 continuation thread，每轮仍使用共享 scheduler，不能静态误报为第二 Scheduler。TEST/OFFLINE 直接 `CollectionEngine()` 的模块有 guard，但 Product packaging 隔离未复核。

## 统一采集引擎还差什么

源码已具备：

- scheduler admission、重复派发保护和资源 budget；
- Owner 生命周期及 exact Task/Session/Generation；
- Raw-first receipt；
- 单源/全局 stop、park、drain、`DRAIN_UNCONFIRMED`、recovery；
- Current/History 的证据保护。

仍缺：

1. 当前主线十类 Product 闭环执行证据。
2. Syslog TCP/UDP 长驻 owner 的混合生命周期证据。
3. Windows/Electron 异常退出、冷启动、进程/socket/句柄释放证据。
4. 未集成成果的主线回归。
5. FIT-AP “IP 仅为最新观测属性”与当前 assignment/address period 模型的最终契约决策。

## 测试状态

- 当前环境未安装 pytest；没有创建 venv 或全局安装依赖。
- 本轮未运行 Python Product、Electron、Renderer、Windows 或真实设备测试。
- 测试文件存在只作为资产证据，不作为 PASS。
- 历史 `docs/development/V2-Takeover-Gaps.md` 中的 Windows/Electron 结果按历史 SHA 记录，不替代本轮当前主线重验。

## ROG 下一步

先集成 A188/B214/C192/C193/D194/E211/F200，再在新主线执行十类 Product 矩阵；优先 F200 H3C parser、FIT-AP identity contract、Syslog dual-protocol lifecycle、无人值守异常恢复和 Raw/Facts/Current/History 对账。不要重复开发 A187/F199 已等价集成的功能，也不要建立第二套公共 Scheduler/Owner/Engine。
