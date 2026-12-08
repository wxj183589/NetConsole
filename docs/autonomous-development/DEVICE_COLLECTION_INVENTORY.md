# 设备采集清单

## 1.5.24 本轮定向回归

LLDP 全量判定、设备采集 Golden、SNMP 能力探测、MESH、心跳、Syslog 及 Ping 共 13 个测试模块、253 项通过。H3C 全局列表在数量与解析结果一致，或无计数但命令边界及表格逐行可核对时，可确认邻居消失。原表中的设备在线结果为既有证据。

| 采集对象 | 入口与协议 | 解析事实与业务去向 | 已验范围 |
| --- | --- | --- | --- |
| AC 基础与 WLAN | h3c_ac_collect_service.collect_h3c_ac_info、collect_h3c_fit_ap_resources；H3C CLI profile | 版本、运行时长、AP 清单、地址、名称、SN、组、上下线、Radio、信道和功率。仓储保存 AC 与资源关系，成功后调用 ApIdentityMapService.ensure_index | WX5540H-HCL，11 条命令、2 台 FIT-AP |
| 单 AP 详情 | collect_h3c_fit_ap_verbose，parsers/h3c/ac/wlan_ap_verbose_parser | 硬件、软件、启动版本、上线时间和当前控制器。详情缓存与稳定身份分开 | 9、10 号线重建库详情读取 |
| AP 收光和接线 | collect_h3c_fit_ap_optical，AP CLI，fit_ap_optical_parser、fit_ap_lldp_neighbor_parser | 本端 RX/TX、端口、邻居和侧别采集时间。批量持久化使用 AcRepository.replace_fit_ap_optical，current 保存 current/previous 快照；既有 optical_history 保留 | 两台 WA6320-HCL 直读 2/2 成功。隔离库历史采样为旧策略证据；当前重复采集不追加 optical_history |
| 交换机 | H3CParser、h3c_command_profile、parsers/h3c，ZTE zxr10/vlan | 设备身份、运行时间、接口及描述、VLAN、LLDP 本端/远端、光模块身份和收发光。光模块端点键为交换机稳定 UUID + 规范化物理接口 | HCL S6850 真实只读采集及隔离 SQLite 写入 55/55，独立 Python 进程重启读回 55/55，完整性/外键/重复端点检查通过。LLDP 解析 2 邻居，消失及恢复用真实 SQLite 定向用例验证；MAC 转发表覆盖面待补 |
| SNMP | device_snmp_client、device_snmp_detect_service | 节点探测与设备能力结果，按 SNMP profile 处理 | test_device_snmp 定向测试，现场各型号节点待验 |
| AC MESH | ac/mesh_link_resident_polling_service、mesh_link_refresh_service | 调度、原始分段、解析告警、链路与 MR 关联。按局点回放 | 轮询与刷新任务用例通过 |
| MR 原始 MESH | parsers/mesh_log_parser、mesh_log_analysis_service | 本端与对端、Radio、信号、协商速率、计数器、窗口与趋势 | 真实压缩日志 15,002 条，两版本结果一致 |
| 无人值守 | UDP Syslog、Heartbeat、FleetPingSupervisor | 原文落盘、状态转换、必要持久化及订阅，停止时回收 worker | UDP/Heartbeat 恢复、实际 fping 通过 |

H3C 协议解析包输出结构化事实。现有 AC 服务还编排采集与仓储，数据归属调整集中在身份服务和 Repository。设备型号与协议覆盖边界见 DEVICE_PARSER_COMPATIBILITY.md。
