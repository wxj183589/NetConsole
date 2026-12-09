# TASK-HZL10-LLDP-AP-ASSOCIATION 验收报告

日期：2026-12-09
局点：`hzl10`
开发数据根：`D:\NetConsoleData-dev`
目标数据库：`D:\NetConsoleData-dev\sites\hzl10\db\devices.db`

## 1. 结论

任务状态：**PARTIAL**

本轮完成了杭州地铁10号线实际 FIT-AP 的只读证据投影修复：对于交换机侧历史 LLDP 快照仍能通过精确 AP MAC、交换机稳定 UUID 和物理端口复核的记录，组织结构继续显示其物理归属，同时保留 `LLDP_SNAPSHOT_STALE` 过期告警，不把历史证据伪装成当前在线证据。

本轮没有修改数据库、没有写入正式数据根、没有修改 AP 设计点位或工程区间，也没有创建实际 AP 与设计 AP 的虚假绑定。

PARTIAL 的原因是：

- 299 条历史精确 LLDP 记录的当前快照已经过期，其中 232 条属于正线车站、67 条属于15号车辆段；正线车站记录可以追溯显示，但仍需新的现场或正式采集快照消除过期状态。
- 303 条记录只有历史/旧侧证据，当前没有可确认的交换机端口证据，本轮不自动归属。
- 13 条记录没有可用的交换机侧当前精确端口证据，其中 1 条为有 AP 身份但无交换机侧精确 LLDP 的实际 AP，12 条为空端口/空 AP 身份记录。

## 2. 变更范围与安全边界

只处理：

- 杭州地铁10号线；
- `D:\NetConsoleData-dev\sites\hzl10`；
- 组织结构工作台读取链路；
- 轨旁 AP 业务已有 LLDP、AC FIT-AP 库存和 AP 身份索引的只读投影。

不处理：

- 杭州9号线及其他局点；
- 车辆段 AP 的组织结构归属（15号车辆段记录只用于排除正线误归属）；
- AP 设计点位与实际 AP 的工程绑定；
- `rail_infra_ap_assignment` 工程区间写入；
- SNMP、现场采集和设备连接。

安全结果：

```text
PRODUCTION_DATA_MODIFIED=0
DATABASE_MODIFIED=0
DATABASES_REMOVED=0
SITE_SCOPE=hzl10 only
```

## 3. 修复前基线

### 3.1 数据库对象数量

| 对象 | 修复前 | 修复后 | 说明 |
| --- | ---: | ---: | --- |
| `devices` | 76 | 76 | 未写入 |
| `device_interfaces` | 3240 | 3240 | 未写入 |
| `device_lldp_neighbors` | 1026 | 1026 | 只读 LLDP 证据 |
| `ac_fit_ap_resources` | 939 | 939 | AC FIT-AP 库存 |
| `fit_ap_lldp_current` | 939 | 939 | AC 侧 LLDP 快照 |
| `ap_identity_entities` | 1022 | 1022 | AP 身份实体 |
| `ap_identity_mac_aliases` | 4697 | 4697 | 精确 MAC/别名索引 |
| `rail_infra_node` | 31 | 31 | 27 车站、2 车辆段、2 控制中心 |
| `rail_infra_device_link` | 34 | 34 | 交换机组织链接 |
| `rail_infra_relation_state` | 27 | 27 | 未写入 |
| `rail_infra_relation_history` | 28 | 28 | 未写入 |
| `rail_infra_relation_audit` | 27 | 27 | 未写入 |
| `rail_infra_ap_assignment` | 0 | 0 | 本轮不写工程归属 |

### 3.2 LLDP 与 AC 库存审计

- AC FIT-AP 库存：939 条；全部有 AC 侧 LLDP 邻居 MAC 字段。
- 交换机侧 LLDP：1026 条；其中有非空邻居 MAC 的记录 1012 条。
- 交换机侧邻居 MAC 与 AC AP MAC 精确匹配：926 条，且每个精确匹配只有一个交换机 UUID、一个本端接口，没有发现多端口冲突。
- 13 条 AC 资源没有可用的交换机侧当前精确端口记录。
- 组织树修复前只显示 341 条当前一致记录；其中站点18、22、25、28、29因快照过期被整体排除，显示为0。

状态组合基线：

| LLDP 状态 | 历史状态 | 数量 | 本轮处理 |
| --- | --- | ---: | --- |
| `MATCHED` | `current_consistent` | 341 | 保持当前精确投影 |
| `LLDP_SNAPSHOT_STALE` | `stale_snapshot` | 299 | 仅在精确身份、交换机 UUID、端口齐全时显示为历史精确 |
| `LLDP_SNAPSHOT_STALE` | `no_current_evidence` | 303 | 不自动归属 |
| `NO_MAC_EVIDENCE` | `current_consistent` | 13 | 不自动归属 |

## 4. 27 个正线车站逐站基线与修复后统计

“交换机侧精确匹配”按交换机侧邻居 MAC 与 AC AP MAC 做规范化后的精确匹配统计。“修复前组织树”是原代码只接受当前一致 LLDP 时的显示数量；“修复后组织树”包含当前精确记录和可追溯的历史精确记录。

| 编码 | 正式站名 | 交换机 | 原始 LLDP | 交换机侧精确匹配 | 修复前组织树 AP | 修复后组织树 AP |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 01 | 浙大站 | 1 | 0 | 0 | 0 | 0 |
| 02 | 黄龙体育中心 | 1 | 14 | 13 | 0 | 0 |
| 03 | 文三路 | 1 | 15 | 14 | 0 | 0 |
| 04 | 学院路站 | 1 | 11 | 10 | 0 | 0 |
| 05 | 翠柏路 | 1 | 21 | 20 | 0 | 0 |
| 06 | 北大桥 | 1 | 24 | 23 | 0 | 0 |
| 07 | 和睦 | 1 | 19 | 18 | 0 | 0 |
| 08 | 花园岗 | 1 | 20 | 19 | 0 | 0 |
| 09 | 渡驾桥 | 1 | 21 | 20 | 0 | 0 |
| 10 | 祥园路 | 1 | 25 | 24 | 0 | 0 |
| 11 | 杭行路 | 1 | 22 | 21 | 0 | 0 |
| 12 | 金德路 | 1 | 21 | 20 | 0 | 0 |
| 13 | 逸盛路 | 1 | 31 | 30 | 0 | 0 |
| 16 | 双城站 | 1 | 45 | 42 | 42 | 42 |
| 17 | 云会站 | 1 | 31 | 28 | 28 | 28 |
| 18 | 东山漾 | 1 | 61 | 57 | 0 | 57 |
| 19 | 仁和站 | 1 | 38 | 35 | 35 | 35 |
| 20 | 启航路站 | 1 | 42 | 39 | 39 | 39 |
| 21 | 八字桥站 | 1 | 62 | 59 | 59 | 59 |
| 22 | 下渚湖站 | 1 | 56 | 52 | 0 | 52 |
| 23 | 舞阳站 | 1 | 51 | 48 | 48 | 48 |
| 24 | 地信小镇站 | 1 | 35 | 32 | 32 | 32 |
| 25 | 春晖公园站 | 1 | 39 | 27 | 0 | 27 |
| 26 | 德清体育中心站 | 1 | 61 | 58 | 58 | 58 |
| 27 | 狮子山站 | 1 | 3 | 0 | 0 | 0 |
| 28 | 浙工大莫干山校区站 | 1 | 67 | 63 | 0 | 63 |
| 29 | 德清高铁站站 | 1 | 37 | 33 | 0 | 33 |
| **正线合计** |  | **27** |  | **805** | **341** | **573** |

15号车辆段另有 67 条精确历史 LLDP 记录，未计入正线车站组织树；14号车辆段另有 54 条精确记录，同样未计入正线车站统计。

修复后组织树的 573 条为：341 条当前一致精确记录 + 232 条正线车站历史精确记录。没有把车辆段记录混入车站。

## 5. LLDP/FIT-AP 匹配与异常清单

### 5.1 已确认匹配规则

只有同时满足以下条件的记录进入组织结构物理投影：

1. 交换机侧 LLDP 与 AC FIT-AP MAC 精确匹配，或已由现有精确身份索引确认；
2. 交换机 UUID 存在；
3. 物理端口存在；
4. AP 身份实体存在；
5. 交换机已经通过稳定 `station_id` 连接到 hzl10 组织车站。

本轮没有使用名称相似度、IP、猜测的 MAC 偏移或 AP 设计点位推导物理归属。

### 5.2 代表性界面核验

下渚湖站实际 AP 示例：

| 字段 | 读回值 |
| --- | --- |
| AP MAC/名称 | `74ad-cba8-cda0` |
| 接入交换机 | `22-下渚湖站` |
| 物理端口 | `gei-0/3/0/1` |
| 组织树 | `下渚湖站 → 车站交换机 → 22-下渚湖站 → gei-0/3/0/1` |
| AP 详情 | MAC、序列号、在线状态、接入交换机和物理端口均可读回 |

### 5.3 未自动归属记录

共 13 条 `NO_MAC_EVIDENCE`：

- 1 条实际 AP：`28 浙工大莫干山校区站 / gei-0/4/0/25 / 74ad-cba8-f700`，AC 记录和身份实体存在，但没有交换机侧原始 LLDP MAC 精确证据；本轮不强行归属。
- 12 条空身份端口记录：
  - `15-舞阳车辆段 / gei-0/4/0/33`；
  - `18-东山漾 / gei-0/3/0/19`；
  - `25-春晖公园站 / gei-0/4/0/20、22、24、26、28、30、32、34、36`；
  - `29-德清高铁站站 / gei-0/4/0/29`。

另有 303 条 `LLDP_SNAPSHOT_STALE + no_current_evidence` 记录没有当前精确端口证据，本轮保留在轨旁 AP 业务数据中，但不显示为已确认组织物理归属。

## 6. 实施内容

代码修改：

- `src/netconsole/application/rail_transit/infrastructure_application_service.py`
  - 组织结构工作台同时接受当前精确 LLDP 和可追溯的历史精确 LLDP；
  - 历史记录标记 `physical_station_source=switch_lldp_exact_stale`；
  - 历史记录标记 `station_affiliation_reason=LLDP_SNAPSHOT_STALE`；
  - 无 AP 身份、无交换机 UUID、无端口或非精确证据仍然跳过。
- `apps/desktop_renderer/src/components/rail-transit/base-data/InfrastructureStationWorkbench.vue`
  - 显示“组织交换机 + 历史精确 LLDP（快照过期）”说明；
  - 保持过期状态可见，不将历史记录显示成当前一致。
- `tests/test_station_ap_workspace.py`
  - 增加历史精确 LLDP 记录进入组织工作台、且保留过期依据的回归测试。

未修改：

- `devices.db`；
- `site_meta.json`；
- `rail_infra_ap_assignment`；
- AP 设计点位、设计区间和实际 AP 设计关联表；
- 其他局点或其他线路。

## 7. SQLite 与文件安全检查

数据库 SHA-256：

```text
修改前：A54E043407E5AD68D1F8C21546CB3FE6836DFDCCA19C98DE887A87E05C7467B7
修改后：A54E043407E5AD68D1F8C21546CB3FE6836DFDCCA19C98DE887A87E05C7467B7
```

验证结果：

- `PRAGMA integrity_check`：`ok`；
- `PRAGMA foreign_key_check`：空结果；
- 数据库文件大小：809,213,952 bytes，前后未变化；
- `devices.db-wal`：0 bytes；
- `devices.db-shm`：运行时 sidecar，未删除；
- 未执行事务写入、checkpoint、VACUUM 或数据库备份覆盖；
- 回滚备份：`NOT CREATED`，原因是本轮没有数据库写入；数据库回滚凭据为上述未变化 SHA-256，代码回滚使用 Git 提交前版本。

## 8. 定向测试结果

| 检查 | 状态 | 结果 |
| --- | --- | --- |
| 组织工作台后端回归 | PASS | `6 passed` |
| Renderer 工作台回归 | PASS | `1 test file, 6 tests passed` |
| Renderer 构建 | PASS | `vue-tsc -b && vite build` 通过 |
| Renderer 构建告警 | PARTIAL | 既有 `::highlight` CSS 伪元素兼容告警、既有 chunk 体积告警 |
| 扩展 `test_rail_module_separation.py` | PARTIAL | 5 个 fixture 失败，原因是既有 fixture 向当前 `devices` 表写入不存在的 `station` 列，与本次修改路径无关 |
| 数据库完整性 | PASS | integrity/FK 通过，且数据库未写入 |

## 9. Electron 实际验收

启动方式：

```text
工作目录：D:\study\NetConsole-Workspace\NetConsole\apps\desktop_electron
命令：pnpm run dev -- --real-dev
DataRoot：D:\NetConsoleData-dev
Site：hzl10
SiteDataMode：READ_ONLY
CollectionMode：DISABLED
PlaybackMode：ENABLED
```

### 9.1 1920×1080 Renderer viewport

- 组织结构页显示杭州地铁10号线、27 个正线车站、14/15 车辆段独立为非正线节点；
- 选择下渚湖站后显示“下挂 AP：52 台”；
- 站点左树显示车站交换机及 AP 数量 52；
- 页面刷新后仍显示下渚湖站 52 台；
- 截图：[electron-1920-restart-readback.png](../../../reports/maintenance/task-hzl10-lldp-ap-association-20261209/electron-1920-restart-readback.png)。

### 9.2 2560×1440 Renderer viewport

- 下渚湖站展开到交换机、端口和实际 AP；
- AP 详情显示 AP MAC、序列号、在线状态、接入交换机 `22-下渚湖站` 和物理端口 `gei-0/3/0/1`；
- 截图：[electron-2560-ap-detail.png](../../../reports/maintenance/task-hzl10-lldp-ap-association-20261209/electron-2560-ap-detail.png)。

### 9.3 轨旁 AP 业务页

实际 Electron 读回：

- 交换机 14；
- AC 资源 939；
- 物理 AP 641；
- 在线 640；
- 离线 299；
- 页面显示 LLDP 快照已过期，且关联诊断没有把过期记录伪装成当前一致；
- 表格同时显示站点、车站交换机、接口、AP MAC 和当前轨旁 AP；
- 截图：[electron-1920-trackside-ap.png](../../../reports/maintenance/task-hzl10-lldp-ap-association-20261209/electron-1920-trackside-ap.png)。

### 9.4 完全退出及重启读回

已执行：

1. 关闭源码 Electron、Vite 和受管 Backend 进程；
2. 确认 CDP 端口释放；
3. 使用同一 `D:\NetConsoleData-dev`、`hzl10` 和任务运行根重新启动；
4. 重新进入组织结构并选择下渚湖站；
5. 读回下挂 AP 52 台、车站树和 AP 端口节点。

重启读回状态：**PASS**。
重启截图：[electron-1920-restart-readback.png](../../../reports/maintenance/task-hzl10-lldp-ap-association-20261209/electron-1920-restart-readback.png)。

## 10. 证据与回滚

验收证据目录：

`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-lldp-ap-association-20261209`

保留的必要证据：

- 1920×1080 组织结构初始/刷新/重启读回截图；
- 2560×1440 组织结构、下渚湖站 AP 详情截图；
- 1920×1080 轨旁 AP 业务截图；
- 本任务 Electron 运行日志目录。

数据库回滚备份：未创建，因为没有数据库写入。若仅回滚代码，使用产品仓库本次提交的父提交；若后续要写入数据库，必须重新执行停写、备份、SHA、事务和 checkpoint 门禁。

## 11. 后续建议

1. 在新的正式交换机 LLDP 采集快照可用后，重新运行只读审计，确认 299 条历史快照是否转为当前一致。
2. 对 1 条 `74ad-cba8-f700` 和 12 个空身份端口补齐可追溯的交换机侧 MAC/端口证据后再自动投影。
3. 不要把历史精确关系直接改成当前一致，也不要通过组织树显示数量反向修改 AP 设计点位或工程区间。
4. 既有 `test_rail_module_separation.py` fixture 需要另立测试维护任务，补齐当前数据库 schema 后再恢复该回归集。
