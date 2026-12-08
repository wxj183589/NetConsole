# 解析兼容性与基线

## 1.5.24 LLDP 响应完整性

使用 WA6522 和 WA6624X 的脱敏输出验证无计数全局列表。完整命令边界及逐行解析一致时接受快照，缺尾提示、截断和接口定向回包保留此前邻居状态。另通过 H3C Comware 7/9、ZTE Goldens 和 SNMP 定向测试。Comware V5 与更多现场型号的本轮覆盖为 `NOT VERIFIED`。

## Phase 2 Golden 复核

本轮重跑 `test_device_inventory_replay.py`、`test_h3c_parsers.py`、`test_fit_ap_optical_partial_success.py` 和 `test_mesh_log_analysis.py`，均通过。现有 Golden 覆盖 H3C Comware 7/9、ZTE 5960X 与脱敏 C89E4。当前解析器、H3C 适配器和 Golden 文件与稳定基线 `8ba3edc3` 的 Git 路径比较无差异。下表完整跨进程逐字段指纹为既有结果。

稳定发行源取自 1.5.23 Full 和 Portable 制品目录记录的 8ba3edc3。分别从 Git 导出的旧版 src 和当前 src 加载解析器，输入同一份 tests/fixtures。两个独立 Python 进程各自校验模块实际路径。对各层字段及所有输出行按稳定 JSON 序列化计算 SHA-256。设备侧四组结果与仓库既有 golden 一并测试。

| 输入 | 对比结果 |
| --- | --- |
| H3C Comware 7、9 合成 CLI 包 | 两组设备快照相同 |
| ZTE 5960X 合成、C89E4 真实脱敏 CLI | 两组快照相同 |
| real_display_wlan_ap_all、real_display_wlan_ap_all_radio | 各 599 项，逐字段指纹均相同 |
| MESH Active/Standby 三行输入 | 3 条，输出和字段指纹相同 |
| 宁波 1 号线 MR 压缩日志 | 15,002 条、721 个解析提示，两版逐项一致 |

test_device_inventory_replay 覆盖空输出、命令错误、截断、未知字段和部分回显。test_h3c_parsers 覆盖 WA6522、WA6624X 的不同 LLDP 列顺序、光模块缺失及阈值缺失。Comware V5 和多型号现场 SNMP 原始节点仍为 NOT VERIFIED。实验 SSH、Telnet 和离线回放的覆盖范围分别见采集清单。
