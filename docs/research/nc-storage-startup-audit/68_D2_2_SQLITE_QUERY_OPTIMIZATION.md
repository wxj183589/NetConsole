# D2.2｜SQLite 查询与缓存优化

状态：`PARTIAL`

## 真实基线

真实 AC Mesh-Link 代表局点的只读 Link 查询计划仍显示 `SCAN vehicle_mr_online_links`；正式新数据根未执行索引迁移。

| 局点 | Snapshot | Link | 冷读整窗首查 P50（ms） | 同一 Reader 第二次（ms） |
| --- | ---: | ---: | ---: | ---: |
| hzdt-09 | 74 | 2,315 | 约 2.3 | 约 0.1 |
| 宁波地铁12号线 | 5,694 | 160,156 | 约 34.5 | 约 0.2 |
| hzl10 | 4,393 | 1,999,008 | 约 313.5 | 约 0.1 |

测量使用 `PathResolver(data_root=...)` 和 `mode=ro&immutable=1`，三次冷 Reader 实例取值；同一 Reader 重复值仅用于确认缓存效果。

## 已实施

- 时间窗口在 Snapshot 最小/最大范围外时先返回空页，不扫描 Link 表。
- Link 总数按完整查询身份缓存，身份包含 `site_id`、来源合同、SQLite 文件 revision、Snapshot/时间/Peer/AP/状态/全文查询条件。
- 游标路径使用 `id > cursor LIMIT ?`；传统页码路径保留 OFFSET 兼容性。
- 查询服务对 Production/只读数据根不再触发 Catalog 写入回填。

## 候选索引结论

D2.1 隔离候选库已证明 Snapshot、AC 时间、Peer+时间、AP+时间复合索引可以把 P95 降至约 0.3 ms，并通过 integrity/FK 检查。但索引会增加候选库体积，正式数据根仍未写入。

因此当前结论为：

- 应继续使用 Reader 级短路、分页和缓存优化；
- 正式索引迁移必须另行获得维护授权、停写确认、备份、Manifest、回滚和重启验证；
- 不用清空缓存掩盖正式库缺少索引的问题；
- 不把 candidate P95 宣称为正式数据根结果。

## 保留瓶颈

HZL10 冷读整窗仍约 313–318 ms，说明无索引的完整历史 Link 首查仍是 P1 瓶颈。下一步优先级是授权的单库 candidate 迁移验证和按 Snapshot/时间段的分段查询，而非立即引入 Rust。

