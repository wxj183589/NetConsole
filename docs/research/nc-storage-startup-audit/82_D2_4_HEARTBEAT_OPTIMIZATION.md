# D2.4｜Ground Heartbeat 数据读取优化

## 根因

HZL10 基线总耗时约 1,144 ms，主要瓶颈是 `ac_identity_enrichment`（1,047.64 ms）。Heartbeat 只需要 MR 的当前身份和状态摘要，却通过旧路径物化分页 Link 明细并触发较宽的 AP 身份查询。

## 修改

`MeshLinkQueryService` 新增 `list_mr_identity_projection()`：只取 MR 设备和最新 Snapshot，再批量解析 AP 身份；Heartbeat 不再调用完整 `_link_rows`。旧注入式服务保留兼容回退。

## 实测

| 指标 | 优化前 | 优化后 |
| --- | ---: | ---: |
| API 总耗时 | 约 1,152 ms | 约 101 ms |
| profile 总耗时 | 1,144.16 ms | 91.99 ms |
| AC identity enrichment | 1,047.64 ms | 11.91 ms |
| MR 数量 | 42 | 42 |

真实 Electron：`D:\NetConsoleRuntime-dev\D2.4-hzl10-r3`；profile 通过 `NETCONSOLE_PERF_PROFILE=1` 写入应用日志。结果：`PASS`。数据数量和 Site 未改变，未以减少数据换取耗时。

## 限制

Hzl10 的 `filters_and_engineering_context` 仍约 56 ms；全量详情页不复用轻量投影。需要完整 Link 明细的调用仍走独立路径。
