# B11 · History V2 归档状态

## 当前交付：只读归档 MR / WMESH 状态投影

`/rail-transit/ground-unattended/history-v2/archive` 的两个状态轨道增加可选
`state` 字段。非状态点不受影响；兼容旧客户端的 `value: number | null`：

| state | value | data_quality | 来源证据 |
| --- | ---: | --- | --- |
| ONLINE | 1 | aggregated | MR 明确 `online`；WMESH 明确 `MESH_LINKUP` 或 `MESH_ACTIVELINK_SWITCH` |
| OFFLINE | 0 | aggregated | MR 明确 `offline`；WMESH 明确 `MESH_LINKDOWN` |
| UNKNOWN | null | aggregated | 查询到了记录，但状态为 `unknown`、SQL NULL、空文本或不认识的值 |
| GAP | null | gap | 来源明确给出 `GAP` 标记；不由相邻时间差或行缺失推测 |

归档只读，保留原始定位引用。不增加数据库列，不把推断状态写回归档。
API 查询时间沿用旧 `hzl10` 归档的时间解释，MR 按 `received_at`、WMESH 按
`event_time`。没有补写设备时间、原始时区、可信度或因果关系；这四项尚需后续
统一 History 存储/多源回放提供真实的独立字段，本次不声称完成。

前端将归档状态绘为离散样本，不连线推断观测间隔；光标注明读到的样本时间，
分别显示“未知”和“缺口”。降采样只保留有限样本，尽量保留各桶的 UNKNOWN
和 GAP 代表，不保证展示每一条记录。非状态指标保持原有缺口语义与绘制方式。

验收用独立构造的 SQLite 归档，验证同一请求跨 API 读取四态、错站记录隔离、
空白和扩展状态不变成离线、已有原始引用及文件字节不变。真实数据验收及 Windows
Electron 实机验收不属于本提交证据。
