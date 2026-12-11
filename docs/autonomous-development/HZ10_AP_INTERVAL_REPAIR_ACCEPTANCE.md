# TASK-HZ10-AP-INTERVAL-REPAIR 验收报告

## 1. 结论

**任务状态：PASS（本任务范围）**

本次只修改开发局点 `D:\NetConsoleData-dev\sites\hzl10`。依据杭德原始工作簿的工程分段、车站控制点、AP 原始公里标、左右线和 AP 顺序，重新处理此前 330 条未关联的杭德正线 AP；330 条全部得到有依据的物理区间关联。

本次不建立统一线路公里标，不修改原始公里标，不创建跨期偏移量，不创建实际 FIT-AP 绑定。

## 2. 来源与审计产物

| 项目 | 结果 |
| --- | --- |
| 原始工作簿 | `杭德地铁车地无线子系统轨旁AP布点方案v1.0.1(初版)2025.12.26 - 文字标红修改.xlsx` |
| 原始工作簿 SHA-256 | `3B2D98A1DCF2FB964F80275D66EABF9C8745DBFFE5A24A35DAC9F6280387EAB3` |
| 逐项结果 | Workspace 证据：`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-ap-interval-repair-20261209\hangde_330_interval_reconciliation.csv` |
| 推导预审计 | Workspace 证据：`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-ap-interval-repair-20261209\hangde_330_interval_reconciliation_preview.json` |
| 仓储/API 读回 | Workspace 证据：`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-ap-interval-repair-20261209\repository_readback.json` |
| 最终数据库复核 | Workspace 证据：`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-ap-interval-repair-20261209\final_database_validation.json` |

源表逐行核对结果：330/330 的源工作表、行号、AP 编号、原始公里标和布点间距可回溯；未发现源行错配或间距校验失败。

## 3. 330 条逐项区间推导结果

### 3.1 推导规则

每条记录使用同一期工程坐标体系，依次核对：

1. 工程分段；
2. 原始 Excel 中的车站/区段分组；
3. 同方向相邻车站控制点；
4. AP 自身原始公里标；
5. 左线/右线与方向；
6. 相邻 AP 间距和源表行号。

未跨二期、三期、杭德延长段直接比较公里标，`continuous_m` 保持 `null`。

### 3.2 330 条状态分布

| 状态 | 数量 | 说明 |
| --- | ---: | --- |
| `RESOLVED_BY_PHASE_LOCAL_STATION_CHAINAGE` | 279 | 同一期相邻车站控制点和 AP 原始公里标共同确定 |
| `RESOLVED_WITH_SOURCE_LANDMARK_ANCHOR` | 38 | 源表“8.区间风景”作为工程控制点，映射到已有正式节点“狮子山站” |
| `RESOLVED_WITH_PHASE_BOUNDARY` | 12 | 设计起点/终点或工程交界边界记录，仍按同一期物理区间处理 |
| `RESOLVED_WITH_CODE_GROUP_RECOVERY` | 1 | 源行缺少分组文字，依据 AP 编号组和相邻里程恢复，保留审计依据 |
| 未解决 | 0 | 无 |

### 3.3 新增关联按物理区间分布

| 物理区间 | 新增关联 | 左线 | 右线 |
| --- | ---: | ---: | ---: |
| 仁和站—启航路站 | 2 | 1 | 1 |
| 启航路站—八字桥站 | 74 | 37 | 37 |
| 下渚湖站—舞阳站 | 66 | 33 | 33 |
| 舞阳站—地信小镇站 | 26 | 13 | 13 |
| 地信小镇站—春晖公园站 | 36 | 18 | 18 |
| 春晖公园站—德清体育中心站 | 38 | 19 | 19 |
| 德清体育中心站—狮子山站 | 26 | 13 | 13 |
| 狮子山站—浙工大莫干山校区站 | 52 | 26 | 26 |
| 浙工大莫干山校区站—德清高铁站站 | 10 | 5 | 5 |
| **合计** | **330** | **165** | **165** |

此前已有的 92 条杭德关联未改动，仍保留原有稳定 `interval_id`。杭德 V3 最终为 422/422 条关联、211/211 左右线。

## 4. 三个工程版本核对

| 工程 | V3 版本 ID | 状态 | 点位 | 左线 | 右线 | 区间关联 | 未关联 | Line ID |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 杭州10号线二期 | `d0d3bba2-457b-4ac2-9156-9b6857d8a019` | published | 90 | 45 | 45 | 90 | 0 | `hzl10` |
| 杭州10号线三期 | `968d5b4f-0b8a-450c-960e-bd9990a3d977` | published | 74 | 37 | 37 | 74 | 0 | `hzl10` |
| 杭州10号线杭德延长段 | `0f95d795-ed3d-48ef-9409-f7d66ee26b95` | published | 422 | 211 | 211 | 422 | 0 | `hzl10` |
| **合计** | — | — | **586** | **293** | **293** | **586** | **0** | — |

原始恢复基线为 638 条设计点：90 + 74 + 422 = 586 条正线点，另有 52 条非正线/辅助资料未进入三个 V3 的正式点位表。非正线源资料仍保留在原始来源和工程元数据中，未删除、未伪造成正线点位。

三个项目均引用同一条线路：`杭州地铁10号线` / `hzl10`。V2 保留为 `archived` 历史版本，V3 为正式发布版本，V3 `revision=3`。

## 5. 物理区间模型与公里标规则

- 正线基础资料中的 26 个物理区间保持不变；上下行方向继续共享同一物理区间身份。
- 本次使用的已发布设计数据实际引用 14 个稳定区间 ID；这是三个工程有 AP 点位覆盖的区间 ID 并集，不代表新建了 14 个区间。
- AP 区间关联使用现有稳定 `interval_id`，没有因左右线、方向或工程分段重复创建物理区间。
- 各工程原始公里标原样保留；工程二期、三期、杭德延长段不互相换算。
- `continuous_m` 保持 `null`，统一线路里程状态为 `not_applicable_by_policy`。
- 车站控制点来自同一期工作簿。杭德源表“8.区间风景”是工程控制点，不新建站点，按现有正式节点链映射到“狮子山站”。

## 6. 数据库变更与完整性

### 6.1 记录数量

| 表 | 修改前 | 修改后 | 说明 |
| --- | ---: | ---: | --- |
| `rail_ap_design_project` | 3 | 3 | 未重复创建项目 |
| `rail_ap_design_version` | 6 | 9 | 三个 V2 fork 为 V3，V2 保留历史 |
| `rail_ap_design_point_identity` | 638 | 638 | 稳定设计点身份不变 |
| `rail_ap_design_point` | 1224 | 1810 | 保留历史版本点位并增加三个 V3 快照 |
| `rail_ap_design_association` | 0 | 0 | 实际 FIT-AP 绑定不在本任务范围 |
| `rail_ap_design_audit` | 23 | 35 | 发布、关联和兼容性元数据清理均有审计记录 |
| `rail_infra_node` | 31 | 31 | 组织节点未新增/删除 |
| `rail_infra_node_name` | 5 | 5 | 名称历史表未改变 |
| `ap_extension_points` | 81 | 81 | 正线设备资料未改动 |

### 6.2 校验结果

- SQLite `integrity_check`: `ok`
- `foreign_key_check`: 0 行
- 设计点身份重复：0
- 项目名称重复：0
- 三个 published V3 未关联点位：0
- WAL checkpoint：`[0, 0, 0]`
- Electron 退出后数据库连接已关闭
- 正式数据根未写入：`PRODUCTION_DATA_MODIFIED=0`
- 删除数据库数量：`DATABASES_REMOVED=0`

### 6.3 数据库文件与回滚

| 文件 | SHA-256/说明 |
| --- | --- |
| 修改前 `D:\NetConsoleData-dev\sites\hzl10\db\devices.db` | `9F4B36A3875D84BA0808ED5FA100F040F0E4C98F3CB783EB3EEFDB9F4FC83F88` |
| 修改后 `D:\NetConsoleData-dev\sites\hzl10\db\devices.db` | `A54E043407E5AD68D1F8C21546CB3FE6836DFDCCA19C98DE887A87E05C7467B7` |
| 回滚备份 | Workspace 证据：`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-ap-interval-repair-20261209\rollback\devices.db` |
| 回滚备份 SHA-256 | `0CB49A3BCF9C2922D86592C11DF2FBD75A440AEBDFF8A18888053C023A1A8AA8` |
| `site_meta.json` | 未修改，SHA-256 `8DFA5B530A97FFEB918044C5B8CC350AE1A5739A0A746B3F828A5D4818A3EC3F` |

回滚备份只生成一份，未复制完整数据根或完整 Site 副本。

## 7. Electron 验收

运行参数确认：

- 数据根：`D:\NetConsoleData-dev`
- 局点：`hzl10`
- 运行模式：`DEVELOPMENT`
- 采集：disabled；业务数据按开发库只读回放

### 7.1 证据

- 杭德延长段 2560×1440：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-ap-interval-repair-20261209\electron-ap-hangde-2560.png`
- 杭德延长段 1920×1080：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-ap-interval-repair-20261209\electron-ap-hangde-1920.png`
- 重启后杭德延长段 2560×1440：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-ap-interval-repair-20261209\electron-ap-hangde-restart-readback-2560.png`
- 重启初始页面 2560×1440：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-ap-interval-repair-20261209\electron-restart-initial-2560.png`

### 7.2 结果

- AP 布点设计首页可打开三个工程版本。
- 二期、三期、杭德延长段均显示 V3“已发布”。
- 杭德延长段读回显示 422 个设计点、左线 211、右线 211。
- 图面可见左右线、原始工程公里标、站点和物理区间。
- 退出 Electron 后重新启动，项目选择和杭德 V3 点位/区间数据仍正确读回。
- 1920×1080 与 2560×1440 均完成界面验收。

## 8. 真实异常与范围外事项

以下事项未被本次区间关联任务强行修改：

1. 原始工作簿“AP归属区间/数量合计”对杭德右线汇总显示 210，但逐条左右线点位和数据库发布版本均为 211；本次保留原始工作簿和行级证据，未删除 1 条点位，也未改写源表缓存公式。该差异列为源资料汇总异常。
2. 组织结构区间视图仍可见历史的“工程位置未确认（32）”提示；这是既有组织结构工程位置状态，不是本次 330 条设计 AP 的 `interval_id` 缺失。本次没有把状态字段批量改成“已确认”，也没有伪造组织工程资料。
3. AP 设计页保留源资料中的非正线辅助工程元数据，因此页面可能显示辅助工程区域提示；这些资料未进入三个 V3 的 586 条正式正线点位表。
4. `rail_ap_design_association=0` 是预期结果；实际 FIT-AP 与设计点位绑定明确留待后续任务。

上述事项不影响本次“330 条正线 AP 基于工程分段车站公里标完成正式物理区间关联”的验收结论。

## 9. 开发数据迁移清单

本次不执行正式迁移。用户后续手动迁移时，仅需按项目现有停机、备份和回读流程处理：

1. 停止正式环境并确认目标局点为 `hzl10`。
2. 先保留正式目标数据库的现有回滚备份。
3. 将开发文件 `D:\NetConsoleData-dev\sites\hzl10\db\devices.db` 作为本任务数据文件，迁移到正式数据根对应的 `sites\hzl10\db\devices.db`。
4. 不覆盖整个 `D:\NetConsoleData-124`，不迁移 Workspace 报告、截图、回滚备份、Electron runtime 或临时目录。
5. `site_meta.json` 本次未修改，不需要随本任务迁移。
6. 迁移后在正式目标环境重新执行 `integrity_check`、`foreign_key_check`、V3 发布状态和 Electron 读回。

本任务实际修改文件只有：

`D:\NetConsoleData-dev\sites\hzl10\db\devices.db`

正式数据根保持零写入。
