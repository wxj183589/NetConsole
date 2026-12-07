# 杭9一期 490 点隔离重建与工程关联验收

2026-12-07 · PARTIAL

| 核验项 | 结果 |
| --- | --- |
| 隔离数据集 | test-data/NetConsole/line9-phase1-490/staging/line9-phase1-source，保存原始 Excel、规范化 DesignData、站名映射、区间、逐点清单和 SHA-256 manifest |
| 设计点位 | 490 个稳定 ID。清空隔离数据库后恢复 490 个，再导入得到 exists |
| 运营站名 | 21 个设计站中，12 个唯一对应真实开发组织节点，9 个待确认 |
| 正式工程区间 | 20 对源表区间中，8 对在隔离库保存为 16 条方向区段，同一物理区间共用 interval_uid；12 对至少一个正式端点未确认 |
| 正线 AP | 左右各 210 个，192 个可通过正式区间投影，228 个保留编号表区间及待确认记录 |
| 辅助与库内 | 34 个出入线点位有里程及线路身份，36 个库内和过渡点位有场段与线路身份，待数值坐标 |
| 真实开发库 927 | 30 台 FIT-AP，2 台已有设计关联。YAP25-01 / YAP25-02 均为上行，正式工程区段 0，页面标记正式区间待配置 |

正式区段边界采用 V1.7 已记录的站台中心参考公里标。正线点位原始公里标和源表归属继续使用编号表。未核实的工程站名有独立待确认状态。业务设计历史继续按既有版本保存，站名编辑同时保留工程名和前一显示名称。

## 数据字典

- `stations.json` 和 `station-name-mapping.json` 使用设计 `id` 作为不随显示名称变化的键，包含 `engineering_name`、`official_name`、`operating_name_status`、`station_uid`、序号、原表行和证据说明。
- `formal-intervals.json` 保存源表端点、正式端点、共享 `interval_uid`、上下行方向区段、起止参考里程及待确认原因。上行小里程至大里程，下行反向。
- `point-verification.json` 包含全部 490 个设计实例的逐点核验结果，分别标记 `formal_linked`、`pending`、`auxiliary_verified` 和 `facility_location_pending`。
- `source-reconciliation.json` 保留两份工作簿 57 项差异，`manifest.json` 记录文件哈希。原始工作簿和真实开发快照明细保存在本机测试目录。

## 验证与遗留

Python 定向 44 项、Renderer 35 项、Ruff、TypeScript、生产构建通过。隔离重建、重复导入、Excel 往返身份核验通过；发布 API 返回 490 点和 192 个正式区段投影。真实 Electron 在 1920×1080 与 2560×1440 分别通过隔离一期 CAD 和真实泉漳站设备状态核对。证据见 Workspace `reports/tests/line9-phase1-490-electron.json`。

九个异名站缺可核对的工程名与运营名对照。这也阻断 12 对区间、228 个正线点位的正式区间关系。36 个库内及过渡点位缺可读取的工程坐标。本轮未做有正式区间的真实 FIT-AP 关联写入或解除实机验收。真实开发业务库和生产库写入 0，隔离库按要求清空重建。
