# 解析兼容性与基线

稳定发行源取自 1.5.23 Full 和 Portable 制品目录记录的 8ba3edc3。分别从 Git 导出的旧版 src 和当前 src 加载解析器，输入同一份 tests/fixtures。两个独立 Python 进程各自校验模块实际路径。对各层字段及所有输出行按稳定 JSON 序列化计算 SHA-256。设备侧四组结果与仓库既有 golden 一并测试。

| 输入 | 对比结果 |
| --- | --- |
| H3C Comware 7、9 合成 CLI 包 | 两组设备快照相同 |
| ZTE 5960X 合成、C89E4 真实脱敏 CLI | 两组快照相同 |
| real_display_wlan_ap_all、real_display_wlan_ap_all_radio | 各 599 项，逐字段指纹均相同 |
| MESH Active/Standby 三行输入 | 3 条，输出和字段指纹相同 |
| 宁波 1 号线 MR 压缩日志 | 15,002 条、721 个解析提示，两版逐项一致 |

test_device_inventory_replay 覆盖空输出、命令错误、截断、未知字段和部分回显。test_h3c_parsers 覆盖 WA6522、WA6624X 的不同 LLDP 列顺序、光模块缺失及阈值缺失。Comware V5 和多型号现场 SNMP 原始节点仍为 NOT VERIFIED。实验 SSH、Telnet 和离线回放的覆盖范围分别见采集清单。
