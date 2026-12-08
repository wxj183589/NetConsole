# 杭州 10 号线恢复验收

2026-12-09，正式局点 hzl10。安装程序版本 1.5.24.0，安装器登记正式数据根 D:\NetConsoleData-124。两次独立 Python 进程以 SQLite 不可变只读连接打开活动站点主库，读取相同 SHA-256 `b23f4ffc564b6fae06b7c25375d5fc4542586ecbd8f9921c92645212430af6e5`，与异常事件事务收据一致。两次均复核 Schema `2026.12.08.lldp_device_identity_v1`，quick_check 为 ok，外键违规为 0。无非空 WAL。

| 验收范围 | 状态 | 读回和原始证据 |
| --- | --- | --- |
| 设备与无线 | PARTIAL | 76 台设备、948 项 FIT-AP 资源。旧备份有 273 条接口属于当前缺少映射的旧 UUID，10 条独有 LLDP 邻居缺 Chassis ID |
| 工程名称 | PARTIAL | 当前工程名称表为 0。成套可信来源待补 |
| 双侧光衰 | PARTIAL | AP 当前 947、交换机当前 1,028。带历史采集时间和上一状态 RX 的分别为 943、1,007，其余分别为 4、21。变化历史 25,461 行，异常事件 131 条 |
| AC MESH 原件 | PASS（文件 SHA-256） | 13,179 个非数据库文件、313,685,848 字节，与历史清单所记录的源端及备份 SHA-256 全相符 |
| 地面归档 | PARTIAL | 当前地面原始目录无非数据库文件。旧 6 次运行与 42 个端点存在于备份，旧端点身份未能唯一匹配当前库存 |
| 在线 MR | PARTIAL | 既有索引 4,395 会话，4,393 有 AC 原文和元数据，2 条仅保留结构化观测。现场实时车载会话待验 |
| 正式 Electron | BLOCKED | 已查安装版本与正式根登记。历史源码隔离环境有两档窗口截图，当前正式根两档窗口动作未执行 |

上一状态以 `optical_current.previous_state_json` 的 RX 和 `previous_collected_at` 同时存在计数。AP 有 263 行、交换机有 326 行当前和上一状态 RX 相同。源码的 AP 身份缓存刷新有定向回归，当前安装制品的实时链路待验。[接口和缓存明细](DOMAIN_RECOVERY_P0_P4.md) · [地面与 MR 归档](DOMAIN_RECOVERY_GROUND_MR.md) · [双分辨率验收](DOMAIN_RECOVERY_ELECTRON.md)

## 事件剩余清单

本轮重新计算正式与旧备份的事件 UUID 差集，复核两条既有事务补入已生效。旧备份主库 SHA-256 `ec9cf924e3abbf971ff4da96b4950447625377f2b1a0a2a3345c3d4e0818e563` 与事务收据一致。差集剩 35 条，10 条仍为 OPEN，24 条已恢复但来源缺精确交换机端口证据，1 条已恢复 AP 事件窗口重叠。清单含每条 UUID、原状态、首次和末次异常侧及时间、恢复时间与保留原因。清单位于 Workspace 的 `reports/maintenance/v124-hz10-ap-events-1aeea699/remaining-events-readback.json`，SHA-256 为 `05299458a0c6b746a4f0cd7951f6fcd76d56af6c217ed4857ac818e6b5846974`。[既有事务与隔离回灌](DOMAIN_RECOVERY_P0_P4.md#p3-光衰与-excel)

本次复核业务写入及重新导入均为 0。
