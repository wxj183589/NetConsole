# TASK-02 九站工程数据基线

2026-12-09，正式注册表九站均通过只读审计。正式库有 88 个组织节点、55 条工程或历史名称、10 条 AP 工程记录。杭州 9 是本轮唯一查到 AP 设计点版本记录的局点，共 870 条。业务恢复和来源对账仍为 **PARTIAL**。

| 局点 | 节点 | 工程或历史名称 | AP 工程记录 | AP 设计点版本记录 |
| --- | ---: | ---: | ---: | ---: |
| 杭州 10 | 31 | 0 | 4 | 表缺失 |
| 杭州 9 | 30 | 55 | 0 | 870 |
| 绍兴 1 | 0 | 0 | 0 | 表缺失 |
| 杭州 4 信号 B 网 | 0 | 0 | 0 | 表缺失 |
| 杭州 4 信号 A 网 | 0 | 0 | 0 | 表缺失 |
| 宁波 6 | 0 | 0 | 0 | 表缺失 |
| 宁波 1 | 0 | 0 | 1 | 表缺失 |
| 宁波 10 | 15 | 0 | 0 | 表缺失 |
| 宁波 12 | 12 | 0 | 5 | 表缺失 |

审计用注册表的 `site_id` 和 `relative_path` 固定局点归属，再从节点表读出 `node_uid`、`node_type`、`code`、`official_name`。既有名称恢复预览按上述四个字段精确对齐同站节点，名称记录另核对 `name_id`、`name`、`name_type`、`source`、`valid_from`、`valid_to`。本次记录每站工程和设计表的实际列及行数，外部工程资料完整性待逐来源校验。[名称恢复预览](../../scripts/maintenance/preview_rail_node_alias_recovery.py)

组织查询与导入在 `rail_infrastructure_router`。组织资产预览、应用和组织节点创建使用 `capability.rail_infrastructure.write`。FIT-AP 工程元数据导入和编辑还要求各自的 AC capability。AP 设计路由使用 `module.rail_ap_design`，项目和版本写入、发布、关联等另要求 `capability.rail_ap_design.write`。工程和设计 Application Service 使用 `BaseDataWriteGuard` 落实写入边界. [工程路由](../../src/netconsole/backend/api/rail_infrastructure_router.py) · [设计路由](../../src/netconsole/backend/api/rail_ap_design_router.py) · [业务写入约束](../../src/netconsole/services/rail_transit/base_data_write_guard.py)

## 复跑

按局点分别统计 `ac_fit_ap_resources.ap_uuid`，再以同局点活动设计关联的 AP UUID 精确求交。登记的九个局点共有 4,332 台当前 FIT-AP，2 台有关联，4,330 台缺少活动设计关联。所有活动设计关联均能对应当前资源。杭州 10、杭州 9、绍兴 1、杭州 4 信号 B、杭州 4 信号 A、宁波 6、宁波 1、宁波 10、宁波 12 的当前资源数依次为 948、189、0、0、0、602、685、914、994。空局点计数表示当前本地资源表为空。

杭 9 的两条活动设计关联来自同一发布版本，两点均属右线上行，里程分别为 50,930 米和 50,810 米。预览解析出的 926 和 927 节点在两个方向共用 `interval:cc40445463f11081`，需新增两个正式方向段。现有组织名为康泰路站、泉漳站。用户提供的工程名为康慈路—泉漳区间，现有 926 节点别名尚无对应记录。

从仓库执行 `python -m scripts.maintenance.audit_rail_engineering_baseline --root D:/NetConsoleData-124`。程序以 `mode=ro&immutable=1` 打开各站主库，拒绝非空 WAL，核对审计前后的主库与注册表状态并将结果输出到标准输出。

本轮结果保存在 Workspace 的 `test-data/NetConsole/_evidence/task02-engineering/formal-baseline/result.json`，SHA-256 为 `cf073348c12b9e332e9c9e2403365e3ae7f4ee28251d66d7e50eb13c46c4d32e`。正式库写入 0。[审计脚本](../../scripts/maintenance/audit_rail_engineering_baseline.py)
