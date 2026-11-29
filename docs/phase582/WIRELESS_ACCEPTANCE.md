# AC 与 FIT-AP 无线管理验收

2026-11-30，REAL_LAB_VM。AC 的 `display version` 实际返回 `H3C Comware Software, Version 7.1.064, Alpha 7165`。修复前业务采集在 `H3C_COMWARE_MAJOR_UNRESOLVED` 终止，运行 ID 为 `b25d130f-f9a7-437d-81bc-6b892ac8e865`。版本解析现能识别 Alpha 构建所属主版本，保留构建标签，只有 Release 行生成正式 release 字段。

| 操作 | 实测结果 |
| --- | --- |
| AC 资源采集 | 运行 `27091b79-739f-4db1-aa49-f4f78c7857f0` 返回 `SUCCESS_WITH_ROWS`，保存一台运行态 AP。 |
| 当前服务关系 | AC UUID `8fba1b14-18be-43d0-9eb3-18fdf29d0874` 关联 AP UUID `3500c57c-f96c-461c-bde6-a7ca0f25fa2a`。型号 WA6320-HCL，状态 Run，MAC 4c48-cb6e-0400，AC 提供的序列号 H3C_4C-48-CB-6E-04-00。 |
| AP 分组 | 详细采集 `aab7ec20-e2f6-4032-950f-968da237fd6a` 按 AC 和 AP UUID 保存 `default-group`。详情页读取同一详情对象的 `ap_group_name`。 |
| 分组成员核对 | AC 实际执行 `display wlan ap-group` 返回 `Total number of AP groups: 1`、`AP group name : default-group`、`APs : 4c48-cb6e-0400`，与详细采集一致。 |
| 连接证据 | AC 汇总返回 1 台已连接自动 AP。FIT-AP 的两次独立 Telnet 会话均返回对应设备提示符并正常断开。 |

分组来自 AC 详细回显，与人工维护的站点字段独立。AC 普通资源采集的 LLDP、BBSSID 解析计数本轮均为零。单 AC、单 AP 环境没有产生跨 AC 迁移或重新上线事件，空组清单、完整多组成员浏览、跨 AC 切换和冲突处理的现场验收仍待完成。AP 光衰及轨旁链路见 [轨旁验收](TRACKSIDE_AP_ACCEPTANCE.md)。隔离根中的 `wireless.json` 和 `wireless-detail.json` 含实测摘要。
