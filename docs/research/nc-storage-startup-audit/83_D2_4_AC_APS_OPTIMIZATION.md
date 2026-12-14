# D2.4｜AC APS / Repository 优化

## 根因

HZL10 的 APS 列表 948 条，基线 API 约 547 ms。profile 显示 `context_and_detail_queries` 约 302.88 ms，是主要剩余阶段；列表并不需要每个资源的完整交换机详情。

## 修改

`AcManagementQueryService._ap_records(include_details=False)` 改为对当前资源和光衰结果调用 `_switch_context_for_resources()`；仅详情路径调用完整 `_switch_context()`。业务字段和 948 条资源数量保持不变。

## 实测

| 指标 | 优化前 | 优化后 |
| --- | ---: | ---: |
| API 总耗时 | 约 546.7 ms | 约 356.0 ms |
| repository/profile 总耗时 | 514.5 ms | 323.47 ms |
| context/detail 阶段 | 302.88 ms | 104.95 ms |
| APS 总数 | 948 | 948 |

结果：`PASS`。后续仍应关注资源/未认证查询约 78 ms、DTO 投影约 86 ms，不应把剩余耗时误判为 SQLite 唯一问题。
