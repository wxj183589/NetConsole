# W313 ROG Action Items

基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
目标：把当前主线实际缺口拆成集成、架构决策和验收任务。CW 不修改生产代码、测试或四库契约。

## P1-01：先收口未集成成果

按顺序核对并集成：

1. A188：Offline MESH exact retry stop。
2. B214：FIT-AP cross-device same-IP isolation。
3. C192/C193：AC history identity / FIT-AP current MAC identity。
4. D194：trackside LLDP address-period fencing。
5. E211：vehicle role window pagination/history。
6. F200：H3C parser and old Facts cold-read compatibility。

A187/F199 已由 patch-equivalent 在当前主线，避免重复 cherry-pick 造成重复实现。每项集成后重新输出：生产代码 SHA、测试代码 SHA、`git cherry` 结果、冲突处理、主线测试命令和实际结果。

## P1-02：立即验证 F200 当前主线回归

当前主线复现样例：

```text
<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready
```

当前 parser 将 hostname 解析为 `2026`，将 app_name 解析为 `DOT-HOST %%10WMESH/5/MESH_LINKUP`。请在集成 F200 前后对比：

- RFC3164 年份 + hostname。
- RFC5424 timestamp/hostname/app/message。
- 数字 hostname（RFC5424 与 RFC3164 分开）。
- WMESH family/type。
- Raw 字节、size、sha256、receipt。
- 旧 Facts 冷读与 verified payload 兼容。
- 解析失败保留 Raw，不伪造 Facts。

不要把 G0 14/14 结果扩大为 9,693 全量。当前仓库没有找到 9,693 全量复测结果，应先拿到真实报文样本、统计口径和结果清单。

## P1-03：FIT-AP 数据模型边界决策

当前主线已经有 FIT-AP 独立业务表和独立整数 ID，但仍有 `fit_ap_assignment_periods`、`fit_ap_mac_periods`、`fit_ap_optical_current_periods` 以及 management address lifecycle references。

ROG 需要明确并记录：

1. FIT-AP IP 是否只作为每次 AC 采集的最新观测属性。
2. `assignment_period` 是否仅表示 AC 归属/替换证据，不能被解释为 DHCP lease/address lifecycle。
3. 不同设备同 IP、同设备改 IP、换机继承物理位置时，各表的唯一身份和历史保存规则。
4. 不要在 CW 分支上擅自修改公共 Schema；形成契约后再由 ROG 总控实施/集成。

## P1-04：十类 Product 闭环执行矩阵

在当前集成后的主线和隔离 Windows 数据根中逐项执行十类：AC、FIT-AP、switch/LLDP、trackside AP、online MR/MESH、offline MESH、Syslog、Quick Ping、Heartbeat、其他有限 SSH/Telnet。

每一类必须保存：

```text
Product/Electron entry
API request/response
Owner and scheduler admission
Task/Session/Generation
Raw receipt and digest
Facts result
Current result before/after
History terminal row
stop/drain/recovery result
process/socket/file-handle release evidence
```

只有实际执行证据齐全才允许写 FULL/VERIFIED。

## P1-05：Syslog TCP/UDP 混合 owner 验收

针对 `ProductRuntimeSyslog`：

- TCP-only、UDP-only、双协议正常启动。
- TCP bind 失败、UDP bind 失败、partial bind、retry-missing。
- 运行中 stop、全局 stop、Electron 异常退出、冷启动。
- Raw tail、Facts promotion、History close、new run 去重。
- socket、listener thread、file handle 的停止前后快照。

不要新建第二套 scheduler；只需把长驻 owner 的 admission、资源预算和 shutdown 语义明确地纳入现有 Product 验收。

## P1-06：无人值守异常矩阵

复用 A187/F199/W298–W300 资产，不重写测试：

- 单源停止不误伤其他来源。
- 多源并发 budget。
- 单源失败其他继续。
- 排空超时保持 `DRAIN_UNCONFIRMED`。
- writer/collector/Electron 异常退出。
- 冷启动 recovery 不重复派发。
- Raw 保留，失败不覆盖 Current，History 可回放。

## P2-01：测试与打包隔离核验

对所有直接 `CollectionEngine()` 的 TEST/OFFLINE/synthetic 文件运行 Product import graph 和 package smoke，确认不会进入正式 Product runtime。不要仅因测试模块存在就删除历史解析能力。

## 不建议重复的工作

- 不重新实现 A187/F199 已在主线等价存在的停止/恢复功能。
- 不重复建立 Scheduler、Owner、CollectionEngine、Raw receipt 或四库事务。
- 不以测试文件数量、历史文档或 Linux 运行结果替代 Product/Windows 证据。
- 不把 branch tip、PUSHED 或 patch-equivalent 直接写成 VERIFIED。
