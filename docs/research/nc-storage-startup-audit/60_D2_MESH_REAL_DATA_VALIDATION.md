# 60｜D2 HZL10 真实 MESH 数据验证与对账

状态：`PARTIAL`（AC Mesh-Link 真实验证 PASS；旧 `mr_raw_mesh` 真实验证和 V2 Electron MESH 回放 NOT VERIFIED）

## 验证方法

使用独立 Harness 对 `ac_mesh_link/snapshots/*/raw/mesh_link_raw.log` 逐文件读取，复用旧版 `H3CComwareV9VehicleMrMeshLinkParser`，再以 immutable SQLite 读取 `vehicle_mr_online.sqlite`，按 Snapshot 数量、设备时间键和 Link 数量进行对账。没有读取或写入备份外的业务数据库，也没有重新生成索引。

## 实测结果

| 检查项 | Raw / Parser | SQLite | 结果 |
| --- | ---: | ---: | --- |
| Snapshot 目录/文件 | 4,393 | 4,393 | PASS |
| Parser 成功 | 4,393 | `parse_status=OK` 4,393 | PASS |
| 空 Raw 文件 | 0 | — | PASS |
| 唯一 AC 时间键 | 4,393 | Snapshot 4,393 | PASS |
| Link 数量 | 1,999,008 | `SUM(link_count)=1,999,008`；Link 表 1,999,008 | PASS |
| AC 时间范围 | 2026-11-20 17:14:43 ～ 2026-11-25 15:25:39 | 相同 | PASS |
| Link 状态 | Blocking 1,492,392；Forwarding 506,616 | 可由明细表复核 | PASS |
| 唯一本端 AP | 918 | — | 观察值 |
| 唯一对端 | 73 | — | 观察值 |
| RSSI | 全部 4,393 Raw 文件有值 | 明细可读 | PASS |

全量 Parser 耗时 15.243 秒，约 288.2 Raw 文件/秒、131,143 Link/秒；该数值是本机单次冷读基线，不代表端到端页面查询延迟。

## 旧版与独立读取对账

真实备份中的 `vehicle_mr_online_snapshots.link_count` 汇总与 Raw Parser 结果逐 Snapshot 对齐，且全量 Link 表数量一致，记录级内容抽样包含本端 AP、对端名称/MAC、Local MAC、状态、RSSI 和 Rx/Tx 包计数。该结果证明“AC resident poll → Parser → 聚合 SQLite”链路可读取且无数量丢失。

尚未完成的对账：Ground `ac_snapshots` 与 Online-MR Link 的全字段记录级关联、MR/AP 工程身份的冲突分类、Excel 导出端到端回放、真实 UI 事件点击定位。原因是旧 `mr_raw_mesh` Catalog 和完整 Session 目录缺失，不能把不同 Authority 强行拼接成“旧 MESH 分析结果”。

## 不能宣称的结果

- `ACTIVE/AP/区间/MR` 过滤：AC Link 原始数据可支持基础字段，但旧 MESH Catalog 查询入口没有真实 Catalog，V2 页面尚未以该来源接入，标记 `NOT VERIFIED`。
- 趋势聚合、导出、取消和并发：已有合成/旧版测试证据，尚未用真实 HZL10 AC Link 完成端到端验证，标记 `NOT VERIFIED`。
- 车载 MR 归档播放和真实 LIVE：备份没有可识别 Session 目录，LIVE 未连接真实设备，标记 `SOURCE DATA UNAVAILABLE` / `LIVE NOT VERIFIED`。
