# 杭州地铁 10 号线组织结构数据完善与数据库治理报告

任务：TASK-HZL10-ORGANIZATION-DATA<br>
执行日期：2026-12-09<br>
NetConsole：1.5.25
最终状态：**PARTIAL**

## 1. 结论摘要

本次只修改了开发数据根 `D:\NetConsoleData-dev\sites\hzl10`，没有执行正式数据迁移，没有写入 `D:\NetConsoleData-124`，也没有触碰其他局点。

已完成并通过数据库与 Electron 读回验证的部分：

- 将站点、区间和站点设备投影统一到唯一线路名 `杭州地铁10号线`。
- 保留 29 个既有节点稳定身份，其中正线车站 27 个，14/15 为车辆段，不作为正线车站。
- 依据现有正式站点顺序生成 26 个物理相邻区间及 52 条上下行记录；同一物理区间共享同一个 `interval_uid`。
- 按用户明确要求将 16 号正式站名修正为“**双城站**”，保留原数据库/公开资料中的“双陈站”为历史别名和来源记录。
- 将正线站点、车站交换机、已有站点 AP 元数据的稳定站点引用对齐；未重建设备 UUID、MAC、序列号或运行态 FIT-AP。
- Electron 在 1920×1080 窗口和 2560×1440 桌面捕获下读回开发数据，关闭后重新启动仍显示同一线路、27 个正线车站和 26 个站间区间。

未达到 PASS 的原因：

- 用户提供的原始 Excel 不是当前通用导入器所要求的布局，预览在读取“已设计 AP 数量”字段时因工作簿实际表头为“已设计”而停止；本次未绕过导入器，也未伪造 AP 设计记录。
- 二期、三期、杭德延长段的原始里程体系尚未取得足够控制点，未把原始公里标换算成统一线路里程。
- 26 个正式区间只写入相邻站点、方向和双向物理身份，里程起止保持未生成；正线 AP 的工程区间、方向和工程属性不在没有可靠来源时自动分配。
- 定向测试中 40 项通过、29 项失败，失败集中在既有测试夹具向 `devices` 表插入不存在的 `station` 列，属于测试夹具/当前数据库 schema 不匹配，不是本次 hzl10 事务的完整性失败。

## 2. 任务请求与附件来源的区分

用户任务是本次执行边界，优先级高于附件中的旧称、旧线路分段和旧里程表达。附件只作为工程来源证据，不能自动覆盖用户对统一线路实体和“双城站”规范名称的明确要求。

附件：`C:\Users\18358\Desktop\杭德地铁车地无线子系统轨旁AP布点方案v1.0.1(初版)2025.12.26 - 文字标红修改.xlsx`
SHA-256：`3B2D98A1DCF2FB964F80275D66EABF9C8745DBFFE5A24A35DAC9F6280387EAB3`

附件核对结果：

- 封面和数量汇总仍使用“杭州10号线二期、三期、杭德线”等工程资料分段名称；本报告将其解释为工程阶段/延长段，不创建独立“杭德线”线路实体。
- 左、右线正线表中存在二期、三期、杭德段独立原始里程；本次保留原始里程证据，不直接比较不同体系的数值。
- 工作簿出现“1.双城站”等文字，支持用户指定的规范名称；现有数据库及公开旧资料仍有“双陈站”记录，因此采用正式名“双城站”+历史别名“双陈站”的兼容处理。
- 红色字体单元格作为来源修改标记记录，不作为对 NetConsole 的操作指令。已识别的红色标记包括 `AP归属区间!B5/B11`、`岔道!A2:H5/F10`、`数量合计!B9`。
- 原始表中二期、三期、杭德段存在辅助线/车辆段/停车场等非正线行；本次没有把这些行批量写入正线站间区间。

附件预览发现的来源问题：

| 项目 | 证据 | 处理 |
| --- | --- | --- |
| 通用导入器字段契约 | 导入器寻找“已设计AP数量”，工作簿实际为“已设计” | 未导入，列为待适配，不猜测字段含义 |
| 里程体系 | 二期示例 `ZDK15+246`～`ZDK20+339`；三期示例 `ZDK+580`～`ZDK4+759`；杭德段示例 `ZDK4+759`～`ZDK31+836` | 保留原始文本，未生成统一线路里程 |
| 工程交界 | 三期和杭德段均出现 `ZDK4+759` | 作为待核实的工程边界控制点，不创建重复车站/线路端点 |
| 数量核对 | 杭德右线汇总与明细、岔道和车辆段出入线明细存在差异 | 不写入正式 AP 设计数量，列入资料缺口 |

## 3. 站点核对总表

`MAIN` 正线顺序严格为 01～13、16～29；14、15 保留为车辆段节点，不补建正线车站，不创建虚拟站点。

| 编码 | 站点/节点 | 类型 | 正线参与 | 稳定 station_id | 结果 |
| --- | --- | --- | --- | --- | --- |
| 01 | 浙大站 | station | 是 | `station:79de655208c3` | 保留 |
| 02 | 黄龙体育中心 | station | 是 | `station:d2db944c7310` | 保留 |
| 03 | 文三路 | station | 是 | `station:a1e0901bdc1e` | 保留 |
| 04 | 学院路站 | station | 是 | `station:b687831b7f85` | 保留 |
| 05 | 翠柏路 | station | 是 | `station:e8b112821098` | 保留 |
| 06 | 北大桥 | station | 是 | `station:7746017d96e9` | 保留 |
| 07 | 和睦 | station | 是 | `station:33faa9d4de38` | 保留 |
| 08 | 花园岗 | station | 是 | `station:d232782ef1fc` | 保留 |
| 09 | 渡驾桥 | station | 是 | `station:3be7639e8e61` | 保留 |
| 10 | 祥园路 | station | 是 | `station:528248279be2` | 保留 |
| 11 | 杭行路 | station | 是 | `station:db479a39e01b` | 保留 |
| 12 | 金德路 | station | 是 | `station:98e53b1940bc` | 保留 |
| 13 | 逸盛路 | station | 是 | `station:822f47146289` | 保留 |
| 14 | 仁和车辆段 | depot | 否 | `station:a73a6c525157` | 保留，非正线 |
| 15 | 舞阳车辆段 | depot | 否 | `station:7cd8dde9af74` | 保留，非正线 |
| 16 | 双城站 | station | 是 | `station:f4dc8e793535` | 正式名修正，稳定身份保留 |
| 17 | 云会站 | station | 是 | `station:de01c65e0bb9` | 保留 |
| 18 | 仁和南站 | station | 是 | `station:b266b6830e7c` | 保留 |
| 19 | 仁和站 | station | 是 | `station:2069cba18303` | 保留 |
| 20 | 启航路站 | station | 是 | `station:c47be2af4b4c` | 保留 |
| 21 | 八字桥站 | station | 是 | `station:840a1c1d1b75` | 保留 |
| 22 | 下渚湖站 | station | 是 | `station:4f1274e02245` | 保留 |
| 23 | 舞阳站 | station | 是 | `station:a1f8fc64c20a` | 保留 |
| 24 | 地信小镇站 | station | 是 | `station:9f057ec1ef66` | 保留 |
| 25 | 春晖公园站 | station | 是 | `station:7fdbff8defc7` | 保留 |
| 26 | 德清体育中心站 | station | 是 | `station:f206f4950cc2` | 保留 |
| 27 | 狮子山站 | station | 是 | `station:4812960ee368` | 保留 |
| 28 | 浙工大莫干山校区站 | station | 是 | `station:55dffe6ef13e` | 保留 |
| 29 | 德清高铁站站 | station | 是 | `station:cca613761d4b` | 保留 |

### 双城站名称处理

- 原正式节点稳定 UID：`00792739-a261-54b1-a8a6-e5326ddad42f`。
- 原正式名称：双陈站；本次按用户明确要求改为：双城站。
- 原 station_id、节点 UID、车站交换机 UUID、AP 记录身份均未更换。
- `rail_infra_node_name` 新增一条历史别名“双陈站”，类型为 `historical`，来源为 `user_explicit_name_correction_and_existing_db`。
- 原始载荷保留旧值和修正原因，未用全局字符串替换修改其他站点。

## 4. 区间核对总表

当前数据库中 26 个物理区间各有一条上行和一条下行记录，共 52 条正式方向记录。每一对方向记录共享同一个物理 `interval_uid`；下行记录反转起终点。区间里程全部保持未生成，不使用估算值。

| 序号 | 相邻正线站点 | 方向记录 | 物理身份 | 里程 |
| ---: | --- | --- | --- | --- |
| 1 | 浙大站 ↔ 黄龙体育中心 | 上行/下行 | 共享 interval_uid | 待核实 |
| 2 | 黄龙体育中心 ↔ 文三路 | 上行/下行 | 共享 interval_uid | 待核实 |
| 3 | 文三路 ↔ 学院路站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 4 | 学院路站 ↔ 翠柏路 | 上行/下行 | 共享 interval_uid | 待核实 |
| 5 | 翠柏路 ↔ 北大桥 | 上行/下行 | 共享 interval_uid | 待核实 |
| 6 | 北大桥 ↔ 和睦 | 上行/下行 | 共享 interval_uid | 待核实 |
| 7 | 和睦 ↔ 花园岗 | 上行/下行 | 共享 interval_uid | 待核实 |
| 8 | 花园岗 ↔ 渡驾桥 | 上行/下行 | 共享 interval_uid | 待核实 |
| 9 | 渡驾桥 ↔ 祥园路 | 上行/下行 | 共享 interval_uid | 待核实 |
| 10 | 祥园路 ↔ 杭行路 | 上行/下行 | 共享 interval_uid | 待核实 |
| 11 | 杭行路 ↔ 金德路 | 上行/下行 | 共享 interval_uid | 待核实 |
| 12 | 金德路 ↔ 逸盛路 | 上行/下行 | 共享 interval_uid | 待核实 |
| 13 | 逸盛路 ↔ 双城站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 14 | 双城站 ↔ 云会站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 15 | 云会站 ↔ 仁和南站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 16 | 仁和南站 ↔ 仁和站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 17 | 仁和站 ↔ 启航路站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 18 | 启航路站 ↔ 八字桥站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 19 | 八字桥站 ↔ 下渚湖站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 20 | 下渚湖站 ↔ 舞阳站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 21 | 舞阳站 ↔ 地信小镇站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 22 | 地信小镇站 ↔ 春晖公园站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 23 | 春晖公园站 ↔ 德清体育中心站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 24 | 德清体育中心站 ↔ 狮子山站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 25 | 狮子山站 ↔ 浙工大莫干山校区站 | 上行/下行 | 共享 interval_uid | 待核实 |
| 26 | 浙工大莫干山校区站 ↔ 德清高铁站站 | 上行/下行 | 共享 interval_uid | 待核实 |

特别核验：

- 13 逸盛路之后直接连接 16 双城站；没有为 14、15 创建虚假正线区间。
- 16 双城站之后为 17 云会站，未出现独立杭德线端点或断线。
- 所有正式区间端点均来自正线站点顺序；14/15 不出现在任何正式正线区间端点中。

## 5. 线路、工程阶段和多里程体系

- `site_meta.json` 的 `line_name` 已从 `杭州地铁10号线二三期+杭得线` 统一为 `杭州地铁10号线`。
- 本次没有创建独立杭德线路实体，也没有把工程阶段名称写成新的物理线路。
- 原始工程阶段保留在 Excel 来源、原始行号和来源核对记录中；本次没有覆盖原始公里标文本。
- 统一线路里程没有在缺少可靠控制点时自动生成。三期/杭德段 `ZDK4+759` 的边界关系只列为待核实工程交界，不创建重复物理站点。
- 当前正式区间的 `mileage_m`、`mileage_text` 为空/未生成，数据库检查确认 52 条方向记录均未填入估算里程。

## 6. 交换机、站点设备和 AP 关联

| 对象 | 整改前 | 整改后 | 结果 |
| --- | ---: | ---: | --- |
| `devices` 设备记录 | 76 | 76 | 未重建设备身份 |
| 组织设备关联 `rail_infra_device_link` | 34 | 34 | 保留 |
| 活跃站点 AP 规划记录 | 16 | 16 | 站点 16 名称同步 |
| AP 站点元数据 | 4 | 4 | 4/4 绑定稳定 station_id |
| 运行态 FIT-AP 资源 | 939 | 939 | 未改运行态身份 |
| 正线车站交换机 | 已有 | 已有 | 16 号交换机显示名同步为 `16-双城站`，UUID/MAC 保留 |

已核对的站点设备引用：

- 16 号交换机稳定 UUID `8ccadb2b-ef5f-4751-ad47-49ff1858c173` 未改变。
- 16 号交换机的名称和站点显示从 `16-双陈站` 同步为 `16-双城站`。
- 16 号站点已有 AP 元数据记录的站点名、稳定 station_id 已同步；18 仁和南站的既有 AP 元数据也补齐稳定 station_id。
- 未发现站点设备引用孤立、重复稳定站点编码或重复节点编码。
- AC、车辆段、停车场和非正线运行态设备未被重新归类为正线 AP。

### 正线 AP 设计关联边界

本次不对没有可靠来源的 AP 自动写入区间、方向或工程属性。当前数据库已有运行态 AP 资源，但没有可安全承接附件全部工程字段的当前 AP 设计表结构；通用导入器又与附件表头不匹配。因此：

- 未把运行态 AP 当作 AP 设计点位。
- 未因 AP 名称或编号相似而跨工程阶段合并设计点位。
- 未为了提高关联率而伪造 AP 区间、公里标、曲线半径、左右线或工程阶段。
- 待 Excel 字段契约和多里程映射核实后，再执行 AP 设计导入和区间关联。

## 7. 数据库修改、备份和完整性

### 修改文件

仅修改以下两个开发数据文件：

1. `D:\NetConsoleData-dev\sites\hzl10\db\devices.db`
2. `D:\NetConsoleData-dev\sites\hzl10\site_meta.json`

没有修改 `D:\NetConsoleData-124`，没有修改其他 `sites`，没有修改源码、正式备份或原始 Excel。

### 记录数量和摘要

| 记录/指标 | 修改前 | 修改后 |
| --- | ---: | ---: |
| 线路名（site metadata） | 杭州地铁10号线二三期+杭得线 | 杭州地铁10号线 |
| 正式站点投影 | 29 | 29 |
| 正线车站 | 27 | 27 |
| 车辆段 | 2 | 2 |
| 正式正线物理区间 | 0 | 26 |
| 正式正线方向区间记录 | 0 | 52 |
| 活跃站点规划 | 16 | 16 |
| AP 元数据 | 4 | 4 |
| 运行态 FIT-AP | 939 | 939 |
| 设备记录 | 76 | 76 |
| 组织设备关联 | 34 | 34 |

### SHA-256

修改前记录：

- `devices.db`：`99A867E3CD92C284D4F8D80832A8253120AAA35915059D916A5588B30C68B224`
- `site_meta.json`：`E29FB071D320195C7B42ED7DFCCE4D1FDEEC7A35F7EB8C6250CD69838A2BBE5B`

最终关闭 Electron 后复核：

- `devices.db`：`D33771D1E6F348C0CB215F124F3BDAA8EDDF94685E850ACF179DFCD276707744`，805,752,832 bytes
- `site_meta.json`：`8DFA5B530A97FFEB918044C5B8CC350AE1A5739A0A746B3F828A5D4818A3EC3F`，421 bytes
- `devices.db-wal`：关闭后未保留非零 WAL

关闭 Electron 后最终校验：

- SQLite `integrity_check`：`ok`
- `foreign_key_check`：0 条
- 站点重复稳定 ID：0
- 站点重复编码：0
- 正线区间端点缺失：0
- 上下行物理身份不成对：0
- 正式区间非空里程：0 条（这是保留真实缺失，不是遗漏伪造）
- 旧正式名称“双陈站”：0 条；正式名称“双城站”：1 条；历史别名“双陈站”：1 条

### 回滚备份

只生成一份必要的回滚备份：

`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\rollback`

- `devices.db`：SQLite Backup API 逻辑备份，805,625,856 bytes，SHA-256 `30B87EA366331B051ADEED3EEF8F8B7C8E392426D23EF7736845A6E03A225FB1`
- `site_meta.json`：440 bytes，SHA-256 `E29FB071D320195C7B42ED7DFCCE4D1FDEEC7A35F7EB8C6250CD69838A2BBE5B`

数据库备份使用 SQLite Backup API，因此备份文件是可恢复的数据库副本，字节级 SHA 不要求与备份前的在线数据库文件相同。回滚前仍应停止应用、保留现场并执行完整性检查。

## 8. Electron 实际验收

启动命令使用 `NETCONSOLE_DATA_ROOT=D:\NetConsoleData-dev`，运行窗口底部实际显示 `数据根：D:\NetConsoleData-dev`，开发后端日志也确认 `site_id=hzl10`。正式版进程保持独立，未切换正式安装版数据根。

| 验收项 | 结果 | 证据 |
| --- | --- | --- |
| 2560×1440 桌面捕获 | PASS | Workspace 证据：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-electron-20261209\electron-final-organization-refresh-2560-clean.png` |
| 1920×1080 Electron 窗口 | PASS | Workspace 证据：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-electron-20261209\electron-final-organization-1920x1080.png` |
| 单一杭州10号线 | PASS | 两个分辨率页面标题、底部线路名一致 |
| 正线顺序 13 后为 16 | PASS | 组织结构树显示 `13 逸盛路` 后为 `16 双城站` |
| 14/15 不作为正线车站 | PASS | 正线车站统计 27；数据库 raw payload 和投影均为 depot/不参与正线 |
| 站点与区间基础资料 | PASS | Workspace 证据：`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-electron-20261209\electron-stations-sections-1920.png`、`D:\study\NetConsole-Workspace\reports\tests\task-hzl10-electron-20261209\electron-sections-1920.png` |
| 页面刷新 | PASS | 开发实例组织结构页执行刷新后仍读回同一线路和站点树 |
| 完全退出后重启 | PASS | 最终修正后停止并重新启动 Electron，组织结构页面重新读回 27/26 |
| AP 设计页 | PARTIAL | 当前页无可展示的正式 AP 扩展设计资料；运行态 AP 资源仍由无线管理模块维护 |

注：1920×1080 验收使用 Electron 窗口尺寸 1920×1080 的实际界面捕获；主机物理桌面捕获为 2560×1440。截图不作为数据库迁移凭据，数据库 SQL 完整性结果和 Electron 读回共同构成验收证据。

## 9. 定向测试

执行：

```text
D:\study\NetConsole-Workspace\NetConsole\.venv\Scripts\python.exe -m pytest -q tests/test_rail_transit_section_generation_service.py tests/test_rail_transit_base_data_query_service.py tests/test_rail_transit_base_data_web_api.py tests/test_rail_transit_station_source_utils.py
```

结果：`40 passed, 29 failed, 1 warning`。

- 通过项覆盖区间生成、部分来源工具和服务级路径。
- 失败项均在既有 fixture 构造阶段向 `devices` 表插入不存在的 `station` 列，错误为 `sqlite3.OperationalError: table devices has no column named station`。
- 未将该测试结果冒充为 PASS；业务数据库完整性和实际 Electron 读回独立通过。
- 测试夹具需按当前 schema 更新后再补跑完整基础资料 API 回归。

## 10. 未解决的资料缺口

1. Excel 导入字段契约：需确认“已设计”与“已设计 AP 数量”的语义及导入版本，再决定是否适配导入器。
2. 多里程体系：需取得二期/三期/杭德段之间的控制点和换算依据，才能填充统一线路里程。
3. 区间里程：当前 26 个物理区间的起止里程全部待核实。
4. 正线 AP 工程属性：需逐行确认 AP 数量语义、左右线、原始 AP 编号、站点/区间归属和端口台账后再导入。
5. Excel 中数量汇总与明细存在差异，岔道和车辆段/停车场出入线不属于本次正线批量写入范围。
6. 现有来源状态仍有历史失效标记；本次没有用新值覆盖来源历史。
7. “双城站”是按用户任务明确要求确定的正式名称；现有公开旧资料/数据库历史值为“双陈站”，已通过历史别名保留，后续应由工程正式文件闭环确认。

## 11. 用户手动迁移建议

本次没有执行迁移。用户确认报告和开发数据后，建议按以下最小文件范围操作，不要覆盖整个正式数据根：

1. 停止正式版 NetConsole，并先对正式目标文件做用户侧可恢复备份。
2. 将开发侧 `D:\NetConsoleData-dev\sites\hzl10\db\devices.db` 迁移到正式对应的 `sites\hzl10\db\devices.db`。
3. 将开发侧 `D:\NetConsoleData-dev\sites\hzl10\site_meta.json` 迁移到正式对应的 `sites\hzl10\site_meta.json`。
4. 不复制正在使用的 `-wal`/`-shm`，不复制整个 `sites`，不迁移 Electron profile、缓存、日志或其他局点数据。
5. 启动正式版前执行正式目标文件的 `integrity_check`/`foreign_key_check`，再由用户按正式环境流程验收。
6. 若正式数据文件结构、schema 或安装版本与本报告不一致，停止迁移并先做兼容性核对。

数据声明：

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
```
