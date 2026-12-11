# HZL10 FIT-AP 自动发现、物理归属及组织结构自动更新验收记录

任务：`TASK-HZL10-AUTO-AP-ORGANIZATION`

状态：`PARTIAL`

日期：2026-12-11（Asia/Shanghai）

## 范围与数据边界

本次只处理 `D:\NetConsoleData-dev\sites\hzl10` 的现有开发数据。未写入生产目录、HZL9、其他局点、设计 AP 或设计点位。

`rail_infra_ap_assignment` 仍是人工工程归属表，本任务没有把物理 LLDP 结果写入该表。自动物理关系使用通用关系表中的 `relation_type='ap_physical'`，保留当前态、历史态和审计记录。

## 实现内容

- 新增 `AutomaticApOrganizationService`，批量读取交换机侧当前 LLDP、AC FIT-AP 资源、AP Identity 和车站交换机组织链接。
- 只使用精确 MAC、精确 Chassis ID 或精确 UUID；MAC 与 Chassis 不一致、身份多解、序列号交叉核验失败、多物理候选或多车站交换机归属均不猜测。
- 车站归属只来自 `rail_infra_device_link -> rail_infra_node(node_type='station')`，不使用设备名称、IP、模糊站名或 SNMP 推断。
- 完整 LLDP 快照中的消失关系保留交换机、端口和车站，状态变为 `historical`；非完整或失败快照不标记消失。
- 相同有效关系幂等更新，不重复写历史；交换机或端口变化写 `replace/update` 历史。
- `ownership_mode='manual'` 的关系不被自动结果覆盖；新观测写入冲突证据并保留人工目标。
- 交换机 LLDP、AC FIT-AP 资源落库以及 AC Identity 重建成功后触发同步；车站工作区以持久化关系为重启安全来源，动态 Trackside 查询只作字段补全。
- 关系读取使用批量查询，避免按 AP 或端口逐条查询。

## 定向验证

### 自动化测试

- `tests/test_auto_ap_organization.py`：`5 passed`
  - 精确 MAC 建立关系和幂等；
  - 端口变化写历史；
  - 完整快照消失保留最后关系；
  - 非完整快照不误标历史；
  - 人工关系保护；
  - 多车站归属产生 `pending`，不猜测。
- 既有回归：
  - `tests/test_device_fact_repository.py tests/test_fit_ap_identity_reconciliation.py tests/test_station_ap_workspace.py`：`50 passed`
- Ruff 定向检查：`PASS`
- `git diff --check`：`PASS`

### 真实 HZL10 开发库

写入前只读基线：

```text
DB = D:\NetConsoleData-dev\sites\hzl10\db\devices.db
SHA256 = 3E0E6C818CF092EB6885DC1A956F5502CCD4E90BF291AC26426E3D68B758A1B1
PRAGMA integrity_check = ok
PRAGMA foreign_key_check = 0 rows
ap_identity_entities = 1022
ac_fit_ap_resources = 939
device_lldp_neighbors = 1026
rail_infra_device_link = 34
rail_infra_relation_state = 27
rail_infra_relation_history = 28
rail_infra_ap_assignment = 0
```

写入前制作了单数据库回滚副本：

```text
D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\prewrite-devices.db
SHA256 = 3E0E6C818CF092EB6885DC1A956F5502CCD4E90BF291AC26426E3D68B758A1B1
```

候选库与 Authority 实库均得到相同结果：

```text
scanned_rows = 872
observed_entities = 805
current_relations = 805
historical_relations = 0
conflicts = 0
pending = 0
unmatched_rows = 67
new ap_physical history = 805
new auto_ap_organization audit = 805
integrity_check = ok
foreign_key_check = 0 rows
Authority after SHA256 = 8D4E1E8BB8C9F9E9731D8C5AE83B01ED05AB60D43A663FB7036FC448B3FAAEF1
restart-safe repository readback = 805 rows
```

候选库二次同步 `history_events=0`，证明当前关系不会重复产生历史。Authority 实库二次同步同样为 `history_events=0`。

本次只调用了 HZL10 开发库的关系同步入口；`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。未执行任何完整数据根复制、生产覆盖、数据库删除或破坏性测试。

### 805 条关系审计与 67 条未匹配清单

2026-12-11 本轮仅对 D:\NetConsoleData-dev\sites\hzl10\db\devices.db 使用 SQLite mode=ro 做复核，未执行同步、事务写入、checkpoint、VACUUM 或 WAL/SHM 清理。以下数字是当前读回结果，不把历史写入动作重复计算为本轮写入。

对 Authority 实库同步结果做只读审计：

```text
current ap_physical relations = 805
unique source_observation_key = 805
unique relation_id = 805
ownership_mode = auto: 805
source = exact_mac: 805
duplicate switch+port = 0
duplicate station+switch+port = 0
multi-AC identity entities = 0
max AC resource per identity = 1
ap_physical history rows = 805
ap_physical audit rows = 805
history action = create: 805
repeat sync new history = 0
manual current ap_physical relations = 0
relation_state ap_physical rows = 805
relation_state total rows = 832
relation_history ap_physical rows = 805
relation_audit auto_ap_organization rows = 805
AP MAC normalized identity/resource equality = 805
AC device identities = 1
max AC per AP identity = 1
```

上述结果说明本次开发库中的 805 条当前关系均来自唯一精确匹配，未发现重复端口、重复站点端口或同一 AP 多 AC 归属。当前库没有人工 `ap_physical` 关系，因此人工关系保护由 `tests/test_auto_ap_organization.py` 的隔离测试覆盖，不能将其表述为真实库中的人工关系冲突验收。

67 条未匹配 LLDP 已按 LLDP 主键逐条导出，并与开发库逐字段核对：

```text
CSV = D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\unmatched-lldp-20261211.csv
补录模板 = D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\unmatched-lldp-authority-enrichment-template-20261211.csv
rows = 67
unique lldp_id = 67
CSV-to-Authority field comparison = PASS
AC_FIT_AP_INFO_MISSING = 67
authority AP name/MAC/AC UUID/AP UUID/serial = NOT_PROVIDED
identity mismatch = 0
identity ambiguous = 0
multiple physical candidates = 0
port ambiguity = 0
```

`AC_FIT_AP_INFO_MISSING` 表示该 LLDP 记录按精确邻居 MAC、Chassis ID 和邻居 UUID 均没有唯一 AP Identity/AC FIT-AP 资源，不能安全生成归属。清单保留交换机 UUID、端口、邻居标识、车站、采集时间和原因，可供后续补充原始 AC/LLDP 证据后复核；本轮没有猜测归属、伪造设备或应用到生产目录。

## 尚未完成与风险

- Electron 冷启动、真实 UI 车站切换、Update All 后读回和进程重启后的界面证据本轮未执行：`NOT VERIFIED`。后续必须用真实 Electron 会话补做，不能以后端持久化测试替代。
- 67 条交换机 LLDP 当前均分类为 `AC_FIT_AP_INFO_MISSING`，清单已完成逐条字段核对；仍需补充对应 AC FIT-AP 或其他权威身份资料后，才能决定是否形成冲突/待定记录。
- 项目 Workspace 布局检查当前为 `FAIL`，原因是已有 `.pytest_cache`、历史未登记 worktree、既有 `temp/electron` 以及外部 DevStatus worktree；本任务未删除或移动这些既有内容。
- P0 完整 Renderer canonical 测试和全量 Python 回归不属于本任务定向门禁，本轮未宣称通过。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
ELECTRON_READBACK=NOT VERIFIED
```
