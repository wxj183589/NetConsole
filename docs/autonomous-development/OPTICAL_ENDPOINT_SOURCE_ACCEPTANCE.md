# 双侧光衰来源与时间验收

2026-12-08。范围覆盖 H3C FIT-AP 链路投影、交换机端口观测、SQLite 最新与变化历史、AC 详情、轨交详情及 FIT-AP XLSX 导出。

| 环节 | 核验结果 |
| --- | --- |
| AP 采集与解析 | AP 诊断命令使用本端 RX/TX。仅有邻居功率时，AP 功率和光口匹配状态分别为空和 unknown。旧字段 neighbor_rx_power 仍可作为历史交换机端口读数。 |
| 交换机侧来源 | 采集服务使用 LLDP 对应设备 UUID 和端口查询 device_optical_modules。取出端口读数时一并传递端口采集时间及设备 UUID。旧批次缺端口时间时，详情与 XLSX 均保留时间空缺。 |
| 最新读数、历史、缓存 | 同一 AC 批次的最新读数与变化历史在一次提交中完成。隔离库重启后，AP 上次有效读数为 −7 dBm，交换机为 −18 dBm，两个端点使用各自采集时间。失败尝试保留独立状态。现有变化投影保留每端点最近 10 次变化，生产留存原始历史另行逐行迁移。读取缓存通过已提交的 SQLite revision 校验。 |
| 异常 | 单独由交换机侧触发的异常按交换机端口采集时间判定新鲜度。 |
| 导出与展示 | openpyxl 打开实际生成的 XLSX，并在同一 AP 行核对 AP 侧 −10 dBm 与交换机侧 −40 dBm。Renderer 测试分别覆盖当前端口读数、缺少原始时间的历史端口读数及未知来源。 |

## 原件回放

从生产根只读回放宁波 1 号线历史交换机批次。相对路径为 `sites/宁波地铁1号线/files/rail_transit/trackside_ap/raw/update_sessions/20260814_105246_a003a6ae/fc9b918d-cd7b-4784-9cf4-4d3454022d3e/optical.txt`，SHA-256 为 `511e67669ba2e0e362a8db89c811ac4e0c6486395fafe6bcf49370f8a7e1dc1d`。同目录 manifest 的采集时间为 `2026-08-14T10:53:29`。产品 H3C 交换机解析器返回 50 个接口，GigabitEthernet1/0/1 的 RX、TX 分别为 −7.99、−6.22 dBm。FIT-AP 本端命令解析以已有实机回显测试覆盖。本轮无同一链路两端同期现场复采证据。

## 验证

- Python 定向回归通过 87 项，覆盖 tests/test_optical_retention.py、tests/test_fit_ap_resource_export.py、tests/test_ac_management_query_service.py 和 tests/test_ac_management.py 中 optical、link_view_model、fit_ap_resource_export 用例。
- 轨交详情 Renderer 回归通过 3 项。修改范围 Ruff 和 Python 编译通过。
- 现网复采、已安装应用及生产数据迁移验收需结合对应部署记录。PRODUCTION_DATA_MODIFIED=0，DATABASES_REMOVED=0。
