# Dot fifth phase (D17–D19) — independent audit, 2026-12-31

正式只读审计基线 nc-v2: `4e326890e7ac56a7f28178f9f6d227afa01e189b`。分支源证据 D13: `97bfdbe006ca88761f0152bad69cf3d432ebd5d1`。三项独立提交均为脱敏报告、样本、哈希和可复跑的样本验证器，仅 Dot 分支，不合入正式主线。未改生产实现、正式 Schema、V1/V2 数据库、原始报文；未重扫 E:/1、未执行 D20、未发起现场采集。

| Task | Commit | Evidence boundary |
|---|---|---|
| D17 | `f941fdfdda0a633c739a0cf8bbee2d91ade03a01` | PASS 真实数据/引用核证；PARTIAL 新实体契约，待 ROG 选定统一整数身份登记或 typed target。 |
| D18 | `05ba36b4ece10aa46f3d25ef417daf8d74e5b36f` | PARTIAL 真实历史关系；PASS 1,166,337 离线行内部关联检查、5 Raw 字节切片；事件时点关系 UNKNOWN。 |
| D19 | `a5e38ca80a39c2c83ae491ef2df3a373d0377eef` | PASS 原20份 Git blob 与新增20份分级资产；G0 19、G1 21、G2 0；Product NOT VERIFIED。 |

## ROG decision

- D17：普通设备/独立 FIT-AP 物理业务实体分开；AC 关联与整数引用设计待批准。不允许用两个互相碰撞的裸 ID 序列继续共用字段。勘误：9001 站点级 SYSLOG RAW_ONLY 的五 NULL 是正式 Schema 要求，原三项引用异常为 SQL NULL 比较假阳性；实际一条光衰 FIT-AP 缺 AC 与站点 profile 缺失仍需核查。
- D18：杭10 244,343 unresolved 不将唯一派生 alias 冒充事件时点实测；杭9 1,349 ambiguous 的候选冲突保持 ambiguous；917,630 matched 是候选证据，历史站点与拓扑 UNKNOWN。peer/local 不互换、不按当前名称回填历史。
- D19：新增 G0 5（3 offline MESH、2 WMESH PARTIAL），G1 15（2 AC/FIT-AP、4 online MR、9 offline），5/5 新 G0 parser、15/15 G1 字节与结构、4/4 两布局兼容通过；既有 20/20 Git blob 及 14 G0 parser 复核。RFC5424 真实报文、AC 原始命令报文缺合格样本，NOT VERIFIED；不制造真实 Golden。
- D20 等待 ROG 固定源码 SHA、正式入口、Actual Tasks/Raw/Facts/History 及原始 SHA、停止、新进程历史读回、资源释放与恢复证据。G2 仅 ROG 实际验收后授权；D13 parser/旧投影 PASS 不等同 Product。

## Deliverables

- D17: `dot/reports/fifth-phase/d17/` (6 reports, sanitized JSON, SHA256SUMS; W314–318 report commit `2567dab5b56ea22057e2e671db7f268cc8844db9`).
- D18: `dot/reports/DOT-D18-MR-MESH-DATA-QUALITY-AUDIT.md`, `dot/datasets/fifth-phase/d18/` (two sanitized JSON).
- D19: `dot/datasets/fifth-phase/d19/` (report, manifest, replay verifier, hash list, 20 new sanitized samples; existing20 referenced, not duplicated).
- Combined exact-byte SHA-256 list: `dot/datasets/fifth-phase/SHA256SUMS.txt` (excludes itself).
