# Phase D0｜22 新旧查询对账

状态：`PARTIAL`（对账器和隔离 fixture 通过；真实旧版数据对账：`NOT VERIFIED`）

## 对账范围

代码：

- `apps/desktop_renderer/src/adapters/historyV2Parity.ts`
- `apps/desktop_renderer/src/adapters/historyV2Parity.test.ts`

对账器比较：

- `source_ids`；
- 查询起止时间；
- 点数量、时间戳、指标、单位、Source ID；
- 点值及允许误差；
- 每指标最小值/最大值；
- 事件数量；
- 数据缺口数量；
- 归档状态。

任何差异返回 `FAIL` 和字段/点位差异，不覆盖旧结果、不自动修正 Raw 或旧数据库。

## 当前证据

隔离测试验证：

1. 相同的合成旧/V2 快照返回 `PASS`；
2. 单点值改变返回 `FAIL`；
3. 四个独立 Adapter 均保留来源、时间范围、缺口和 Raw 引用；
4. 适配器缓存返回拷贝，调用方修改不会污染缓存事实。

## 未完成对账

当前 D0 明确禁止访问真实数据根，因此没有把旧版 Ground/MESH/Online MR/Archive 的实际结果接入对账器。旧版查询仍是业务基线；真实数据、真实归档状态、真实 Raw 证据和运行态数值均为 `NOT VERIFIED`。后续绑定真实 Adapter 时，必须先在授权的隔离数据集上完成同窗、同指标、同精度对账。
