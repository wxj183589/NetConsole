# W313 无人值守生命周期缺口

审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
总体状态：PARTIAL。该报告继承 A187/A188/F199 的核验范围，不重复开发或新建测试。

## 1. 现有成果状态

| 成果 | 当前主线状态 | 本轮判断 |
|---|---|---|
| A187 三源显式停止冷恢复 | 原始 tip 未合入，但 patch-equivalent 已由主线 `9d2b351...` 提供 | INTEGRATED（等价 patch），本轮未重跑 |
| F199 native probe pause | 原始 tip 未合入，但 `git cherry` 为 patch-equivalent，主线有等价测试 `3b7374d...` | INTEGRATED（等价 patch），本轮未重跑 |
| A188 Offline MESH 精确停止 | 分支 `bbc7a2c...` 仍有 4 个未集成 patch | PUSHED，未 INTEGRATED |

## 2. 场景核对

| 场景 | 当前代码证据 | 当前主线/历史证据 | 结论 |
|---|---|---|---|
| 单源停止 | `CollectionScheduler.cancel_owned/cancel_pending`、各 runtime exact owner cancel、Quick Ping/Heartbeat/optical/switch routes | A187/F199 等价代码在主线；本轮未执行 API 或 native process | PARTIAL / NOT VERIFIED |
| 多源并发 | Catalog runtime-shared max_active=2；Heartbeat batch、Mesh cycle、cross-source coordinator 有 budget | 测试资产存在，Windows 历史文档有局部记录；当前 SHA 未重跑 | PARTIAL / NOT VERIFIED |
| 单源失败、其他继续 | scheduler jobs 独立、owner terminal outcome 独立、Raw/Current exact proof | 未执行组合故障；不能从静态结构判定 | NOT VERIFIED |
| 全局停止 | `v2_persistent_catalog_child.py` 先 request owners/heartbeat/quick ping/syslog，再等 drain；scheduler shutdown | 历史 docs 有受管证据，但本轮未重验 | PARTIAL / NOT VERIFIED |
| 排空超时 | `DRAIN_UNCONFIRMED`、park exact device、recovery/release guards | 代码存在，未执行超时或 Windows 资源快照 | PARTIAL / NOT VERIFIED |
| Writer 异常退出 | Raw/receipt recovery、`v2_product_runtime_*_recovery.py`、Catalog recovery claim | 历史文档记录多个受管 recovery 场景，但不绑定本次新主线重跑 | PARTIAL / NOT VERIFIED |
| Electron 宿主异常退出 | Electron backend/child shutdown and reopen tests exist；Catalog child supports recovery | 当前环境没有 Electron/node_modules，未执行 | NOT VERIFIED / BLOCKED |
| 冷启动恢复 | runtime admission、retired task recovery、resident plan recovery、exact task/session proof | `tests/test_v2_product_runtime_*` 资产存在；本轮不执行 pytest | PARTIAL / NOT VERIFIED |
| 不重复派发 | scheduler job id + active device key + owner token；resident plan recovery claim | A187/F199 等价代码在主线；当前未执行重复派发反例 | PARTIAL / NOT VERIFIED |
| Raw 证据保留 | Raw-first/receipt checks，各 owner 对已封存 Raw 使用 exact binding | CODE VERIFIED；无当前运行 receipt 对账 | PARTIAL / NOT VERIFIED |
| Current 保护 | optical/switch/AC/MR owner 在 terminal History/receipt 不确认时拒绝 Current；失败不应覆盖有效 Current | 静态路径存在，故障运行未执行 | PARTIAL / NOT VERIFIED |
| 资源释放 | scheduler shutdown/join，park release，native owner drain，Syslog held release | Windows socket/process/file-handle 证据未在本轮提供 | NOT VERIFIED |

## 3. 关键判断

1. A187/F199 的等价 patch 已在主线，不能继续创建同一功能的重复任务；但“等价存在”不等于本轮已重跑通过。
2. A188 当前不在主线，因此 Offline MESH 的 exact retry stop、任务不重复创建和 UI/History 回读不能作为当前主线完成能力。
3. `STOP_REQUESTED`、`DRAIN_UNCONFIRMED`、`RAW_ONLY` 和 `COMPLETED` 必须分别核对；当前代码有这些状态/分支，不能因状态枚举存在就写成执行通过。
4. 当前没有证据证明 Electron 异常退出后所有 Syslog TCP/UDP listener、Heartbeat native probe、SSH 子进程和句柄全部释放。

## 4. ROG 需要提供的最小证据包

对每个场景，在隔离 Windows 数据根执行并保存：

```text
main SHA / build ID
launch_id / generation_id
Task IDs / Session IDs / owner token scope
Raw file + receipt digest
Facts count and parser outcome
Current before/after
History terminal row
scheduler active/pending/parked snapshot
process tree / TCP+UDP sockets / file handles before and after
shutdown or recovery result
```

没有该证据包，W313 只能保持 PARTIAL/NOT VERIFIED，不能升级为 FULL 或 VERIFIED。
