# TASK-01 采集解析定向回归

2026-12-09，测试基线 `c824411e`。Windows 工作区离线定向 pytest 执行 22 个模块，初次 530 项通过、1 项失败。修正光功率样本的时间后，同一套定向测试 531 项全部通过。包含现场未验收范围的整体状态为 **PARTIAL**。

| 用户范围 | 本轮覆盖 | 状态 |
| --- | --- | --- |
| Comware V5/V7 | V5 AC 只读命令能力和 V7 命令族/版本配置，H3C 设备信息、接口和 VLAN 解析。V5 现场输出回放未核实。 | PARTIAL |
| AC 主备/独立 | AC 查询、控制器选择、资源合并与独立部署 DTO。主备切换实测未运行。 | PARTIAL |
| FIT-AP 身份 | 资源身份对账、序列号/MAC 去重、冲突与查询范围。 | PASS（离线） |
| AP WLAN / Radio / Mesh | WLAN verbose、AP group、AP/Radio 地址和 MESH 链路查询。 | PASS（离线） |
| LLDP 邻居发现和消失 | H3C/ZTE LLDP 样本解析、身份对账和历史缺失处理。 | PASS（离线） |
| AP 光衰 | AP 两种端口诊断样本、接收/发送功率与阈值、单端缺失、AP 光收集部分成功。 | PASS（离线） |
| 交换机光模块与双侧光衰 | H3C/ZTE 光模块样本、双侧光功率和独立告警。ZTE 连接失败后历史值检查通过。 | PASS（离线） |
| SNMP 多型号 | SNMP v1/v2c、固定 OID、传输重试、Walk 停止条件与凭据脱敏。现场多型号验证未运行。 | PARTIAL |
| 轨旁 AP 业务解析 | 工作范围、快照、光功率状态及关联。ZTE 连接失败后历史值检查通过。 | PASS（离线） |
| 地面无人值守 | ARP 字段、分页、身份与失败保留，Syslog 字段及 Radio 关联。现场长时采集未运行。 | PASS（离线） |
| 车载 MR 实时采集 | 在线 MR 诊断解析、采集与车载 MR 测试替身。现场实时采集未运行。 | PASS（离线） |

`test_zte_connection_failure_does_not_present_old_realtime_state` 中，连接失败状态和 stale 标记符合预期。本轮 RX/TX 均为空，最后已知 RX 预期为 `-7.10`，实测 `-7.0`。初始 `-7.0` 样本没有显式时间，仓储使用运行当天时间，晚于固定在 2026-08-02 10:00 的 `-7.10`。现在初始样本固定为同日 09:00，原预期通过。独立核验确认时间相等时，生产投影保留已存样本。

## 运行与存储证据

| 运行 | 结果 | 回收 |
| --- | --- | --- |
| `task01-parser/offline-regression-01` | 530 通过，1 失败 | 回收 1,963 个文件，实际分配字节 149,822,152。保留本轮失败项证据。 |
| `task01-parser/optical-isolated-01` | 1 失败 | 回收 3 个文件，实际分配字节 4,104。保留本轮失败项证据。 |
| `task01-parser/optical-timestamps-01` | 15 通过 | 回收 51 个文件，实际分配字节 19,863,216。 |
| `task01-parser/offline-regression-fixed-01` | 531 通过 | 回收 2,174 个文件，实际分配字节 240,720,592。 |

运行命令的测试模块、结果和失败回溯记录在 Workspace 的 `test-data/NetConsole/_evidence/task01-parser/<run>/result.json`，每次运行的文件清单及回收统计见同目录 `run-cleanup.json`。本轮现场网络写操作和正式数据写入均为 0。
