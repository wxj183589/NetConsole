# 杭州 9 号线恢复验收

2026-12-09，正式局点 hzdt-09。安装程序版本 1.5.24.0，安装器登记正式数据根 D:\NetConsoleData-124。两次独立 Python 进程以 SQLite 不可变只读连接打开活动站点主库，读取相同 SHA-256 `75d7dc3b5700ae856331f0d24152ea2ee9de60c5fd8776abc5a67dd1787c553e`。两次均复核 Schema `2026.12.08.lldp_device_identity_v1`，quick_check 为 ok，外键违规为 0。无非空 WAL。

| 验收范围 | 状态 | 读回和原始证据 |
| --- | --- | --- |
| 设备与无线 | PASS（只读） | 117 台设备、189 项 FIT-AP 资源。已有对账登记 251 条 LLDP 邻居和 378 项 Radio |
| 工程名称 | PASS（只读） | 55 条工程及历史名称已读回。首次写入的 104 表范围与隔离回灌见名称收据 |
| 双侧光衰 | PARTIAL | AP 当前 189、交换机当前 473。带历史采集时间和上一状态 RX 的分别为 186、401，其余分别为 3、72。变化历史 3,091 行，异常事件 88 条 |
| AC MESH 原件 | PASS（文件 SHA-256） | 226 个非数据库文件、831,980 字节，与历史清单所记录的源端及备份 SHA-256 全相符 |
| 地面归档 | PASS（历史归档证据） | 168 个非数据库文件、404,121,258 字节逐个哈希相符。既有专项另证实 3 个 READY ZIP 的包及清单 SHA-256 和成员 CRC |
| 在线 MR | PARTIAL | 既有逐项清单登记 74 个 AC 采集会话，均有原文和元数据。现场实时车载会话待验 |
| 正式 Electron | BLOCKED | 已查安装版本与正式根登记。历史源码隔离环境有两档窗口截图，当前正式根两档窗口动作未执行 |

上一状态以 `optical_current.previous_state_json` 的 RX 和 `previous_collected_at` 同时存在计数。AP 有 27 行、交换机有 187 行当前和上一状态 RX 相同，状态变化还可能来自 TX 或状态码。现场新的侧别读数、时标和采集状态另行验收。

AP 身份缓存刷新有源码定向回归。当前安装制品的同一链路实时验证待执行。工程名称的原事务收据位于 Workspace 的 `reports/maintenance/v124-hz9-node-alias-ad99f86c/receipt.json`。[P0–P4 恢复](DOMAIN_RECOVERY_P0_P4.md) · [地面与 MR 归档](DOMAIN_RECOVERY_GROUND_MR.md) · [双分辨率验收](DOMAIN_RECOVERY_ELECTRON.md)

本次复核业务写入及重新导入均为 0。


## 2026-12-09 安装版隔离切换与重启

安装版 1.5.24.0 使用杭州双站主库切片，总计 907,251,712 字节，另有注册表和站点元数据。初次只传入环境局点提示时，双站根以 ACTIVE_SITE_AMBIGUOUS 拒绝启动。复用候选已验证的 application.json 后，安装版 PID 64424 启动实际活动站 hzl10，通过数据管理页的切换与确认控件完成 hzl10 → hzdt-09 → hzl10。每次均核对 API 活动站与隔离根，随后正常关闭。独立启动 PID 63964 无显式局点提示，Backend、Renderer 和托盘均读回 hzl10，收到后端关闭确认，退出码为 0。

启动、双向切换与重启记为 PASS（双站隔离主库）。未复制附件、侧库或完整业务根。正式根窗口、双分辨率操作与真实采集仍按上表范围验收。收据位于 Workspace 的 test-data/NetConsole/_evidence/domain-recovery-1524/hangzhou-install-slice/installed-switch-restart-receipt.json，SHA-256 为 1ddb6ee3bc1f151231a3e741be3055b021e60dad9d3ac5e03dc5ac3530963746。

## 正式安装态复核

正式安装版 1.5.24.0 已切换至本站并完成设备读回。验收后恢复原活动站 hzdt-09，正常退出。进程及重启覆盖范围见 Workspace 收据 `test-data/NetConsole/_runs/domain-recovery-1524/formal-installed-five-sites.json`，SHA-256 为 `c4f4cda0fcb969b5f8fbaa85f5e9504802a51e04ef42e219cdf080cad0a935bc`。
