# D2.3｜AC Mesh-Link 与旧 MESH 工作区报告

更新时间：2026-12-12

状态：`PARTIAL`

## 1. 来源不能合并

| 来源 | 真实代表局点 | 本轮处理 |
| --- | --- | --- |
| AC Mesh-Link Raw + Online-MR | `hzdt-09`、`hzl10`、宁波12 | 只读 Archive Reader、缓存身份和真实数据规模分层 |
| 旧 `mr_raw_mesh` Catalog/SQLite | 7 个局点不同程度存在 | 保持独立 Capability/Schema 探测，不伪装为 AC Mesh-Link |
| History V2 页面 | 公共展示组件 | 真实与合成数据分开标识，Synthetic 不计入真实通过 |

## 2. 真实 AC Mesh-Link 页面证据

- `hzdt-09`：AC Raw 74 个 Snapshot、2,315 条 Link；MESH 页面没有可持久化来源，按页面能力缺失显示，不填充 Online-MR 数量。
- 宁波12：AC Raw 755 个快照目录、Online-MR 5,694 Snapshot/160,156 Link；MESH 页面实际显示 8 个来源、732,713 条链路记录。这是独立的旧/持久化分析来源计数，不能与 AC Raw Link 数量相加。
- `hzl10`：AC Raw 4,393 Snapshot、1,999,008 Link；旧 MESH 页面显示 0 个持久化来源。大局点 AC Raw 可读不等于旧 MESH Catalog 已建立。

## 3. 旧 MESH 兼容性现状

资产盘点发现旧 MESH Catalog/SQLite 的表数量存在 1、4、7 等结构，局点间同时出现 v1/v2/v3 形态和空库。已知 H4 A/B 等小数据局点存在旧版本目录，但不应因目录存在就报告可回放。没有非空、字段已对账的 v1/v2 Session 前，公共组件不应承担版本语义转换。

本轮没有点击“扫描本地日志”“导入原始 MESH 日志”或“生成分析报告”，因为这些入口可能建立或更新持久化分析索引；真实数据安全要求是只读。结果为：

- 旧 MESH 文件/Schema 资产：已盘点；
- AC Mesh-Link Reader：已完成真实三局点服务层读取；
- 旧 MESH Electron 写入型索引扫描：`NOT RUN`；
- 非空 v1/v2 完整回放对账：`BLOCKED / NOT VERIFIED`。

## 4. 下一步技术边界

1. 为每个 Catalog 版本建立独立只读 Adapter 和 capability contract；
2. 在隔离 candidate 或用户提供的只读 Session 上完成字段、时间、链路数和告警对账；
3. 只有获得明确维护授权后，才讨论建立持久化索引；
4. AC Mesh-Link、Online-MR、旧 MESH 三者继续分开统计、分开缓存、分开报错。

