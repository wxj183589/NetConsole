# PR #137 缺口收敛与最终验收

日期：2026-12-09
分支：`codex-A/netconsole-wireless-org-ap-data`
验收基线：产品 `5ad41f81`（PR 开发起点）
产品验收提交：`1484871b6b989cb6ced2b023b326a2449c0f3d43`
PR：[#137](https://github.com/wxj183589/NetConsole/pull/137)，当前已被 GitHub 合并；本轮未执行合并操作

## 最终结论

| 维度 | 结论 | 说明 |
| --- | --- | --- |
| A. 软件实现验收 | **PASS** | station_id 当前 schema、AP 设计实际 Electron 画布、无线/AP Identity/工程属性相关自动化回归均完成；本轮新增修复已通过定向测试。 |
| B. 现场设备与真实业务环境验收 | **PARTIAL** | 已对授权模拟器 `192.168.56.2` 的 Comware V7.1.064 完成 SSH/Telnet 只读命令、AP/AP Group 解析、分页关闭、BS/DEL 原始交互；Comware V5/V9 现场设备仍未完成直连。 |
| PR #137 总状态 | **PARTIAL** | 未降低验收标准，不把 V7 模拟器结果外推为 V5/V9 现场通过。 |

## 1. station_id fixture schema 根因与修复

### 根因

- 当前分支第一次完整失败为：`tests/test_rail_infrastructure.py::test_station_device_affiliation_projects_organization_and_rejects_legacy_conflict`，异常为 `sqlite3.OperationalError: table devices has no column named station_id`。
- 在空数据库上调用当前 `Database.initialize()` 后，`devices` 已不再包含退役的 `station`、`station_id`、`project_phase`；当前权威工程字段位于 `rail_device_engineering`，数据库元数据包含 `legacy_device_engineering_retired=1`。
- 在冻结基线 `github/main`（`121485ef`）分离复现同一异常，说明根因是既有测试 fixture 仍直接写退役列，不是本轮迁移回归、API 合约回归或生产数据问题。

### 修复

- 生产读取路径统一通过 `device_engineering_read_source(conn)` 投影当前工程属性，并保留旧库兼容 fallback。
- MR 创建/更新不再写 `devices.station`，改为在同一事务内写 `rail_device_engineering.station_name`。
- 受影响 fixture 改为写当前 `devices` schema 和 `rail_device_engineering`；需要模拟已删除站点的用例直接构造 canonical stale binding，不删除约束、不跳过失败。
- 同步修正轨道基础资料 Web/Edit API 的站点来源设备 fixture 和断言。

## 2. 定向测试证据

以下均为本轮当前分支执行结果：

| 范围 | 命令/结果 | 状态 |
| --- | --- | --- |
| P2/P3 | `pytest tests/test_rail_transit_base_data_web_api.py tests/test_rail_transit_base_data_edit_api.py tests/test_rail_infrastructure.py ... -q` | **172 passed, 20 warnings** |
| 迁移 | `pytest tests/test_database_upgrade_framework.py tests/test_database_upgrade_api.py tests/test_unified_data_root_migration.py -q --tb=short` | **30 passed, 1 warning** |
| 基础资料 API | `pytest tests/test_rail_transit_base_data_web_api.py tests/test_rail_transit_base_data_edit_api.py -q` | **53 passed, 2 warnings** |
| H3C 无线回归 | H3C/AP 采集、Comware V5/V7/V9 parser 与历史回放定向 suite | **295 passed** |
| AP Identity | AP identity、MAC 标准化、组织/拓扑/三业务投影定向 suite | **150 passed, 1 warning** |
| Renderer | 相关 renderer 定向 suite | **95 passed** |
| Electron | Electron 测试套件 | **44 files / 354 passed** |
| Renderer build | 生产 renderer build | **PASS**，仅保留既有构建警告 |

V5/V7/V9 日志回放仍保持既有解析证据：V5 fixture 组与 AP 行解析、V9 AP Group 解析通过；这些是离线回放，不替代现场设备验收。

## 3. AP 布点设计 Electron 实际画布验收

### 隔离数据

- 隔离根：`C:\Users\18358\.codex\worktrees\netconsole-wireless-org-ap-data\test-data\NetConsole\_runs\electron-ap-design-20261209-run4`
- 测试项目：`PR137 隔离画布验收项目`
- 测试内容：已发布 V1、5 个设计点位（左线 3、右线 2）、2 个测试车站、测试区间及 DXF 图纸。
- Electron 使用独立端口 `5175` 和独立数据根启动；未使用生产数据，也未修改主工作树运行实例。

### 实际操作结果

| 用例 | 结果 |
| --- | --- |
| AP 布点设计入口、项目打开 | **PASS** |
| 车站/区间设计图显示 | **PASS** |
| 左右线显示与点位定位 | **PASS**；区间选择后显示 `Z01-01/Z01-02/Y01-01/Y01-02` |
| 纵横比例、图纸文字和 AP 编号 | **PASS** |
| 适应窗口、缩放、拖拽平移、重置视图 | **PASS** |
| 图层与筛选 | **PASS**；工程线、AP 标签等图层已实际切换 |
| 侧栏展开/收起 | **PASS**；收起后绘图区恢复，展开后未造成不可用压缩 |
| 站点选择定位 | **PASS**；测试站 A 显示 `左线 2 · 右线 1` |

截图为实际 Electron 原生窗口 `PrintWindow` 截图；文件名中的 `1920x1080` 是逻辑验收分辨率，Windows 显示缩放下文件物理像素为 2576x1408，不是静态拼图。

证据目录：

`C:\Users\18358\.codex\worktrees\netconsole-wireless-org-ap-data\test-data\NetConsole\_runs\electron-ap-design-20261209-run4`

主要截图：

- `ap-design-interval-filter-1920x1080.png`
- `ap-design-interval-filter-collapsed-1920x1080.png`
- `ap-design-zoom-pan-interval-1920x1080.png`
- `ap-design-fit-interval-1920x1080.png`

Kiteline 已发送 Electron 图文验收报告 `pr137-electron-acceptance-report.json`。

## 4. 无线管理、AP Identity 与工程属性回归

- Comware V5 AP Model、AP Group；Comware V7/V9 AP Group；AP 分组与库存关联；MAC 唯一性；部分采集失败保留；历史有效数据保护：**PASS（自动化/离线回放）**。
- 地面无人值守、车载 MR、离线分析的统一 AP Identity、MAC 标准化、名称修改后的查询、组织更新后的查询、静态拓扑与 AC 采集融合、来源追溯和缺失不伪造：**PASS（自动化）**。
- 设备建设阶段、调试/收集属性编辑，多设备编辑，接口继承/独立覆盖/动态更新，轨旁 AP 按接口有效建设阶段筛选，以及一期/二期隔离：**PASS（自动化及 API 后台目标检查）**。
- 本轮没有重新实现 AP Identity 或控制台专项；修改限于退役 `devices` 工程字段的 canonical fixture/投影兼容和 MR 写入路径。

## 5. 模拟器及现场设备边界

授权目标：`192.168.56.2`，用户名 `admin`，密码 `admin`。

| 连接 | 结果 | 实际证据 |
| --- | --- | --- |
| SSH | **PASS** | 登录成功；`display version` 识别为 H3C Comware 7.1.064 / WX5540H-HCL；`display wlan ap all` 解析 2 个 AP；AP Group 默认组/命名组均解析；BS/DEL 均得到终端回显序列。 |
| Telnet | **PASS** | 登录成功；同一只读命令与解析结果通过；`screen-length disable` 会话级关闭分页；BS/DEL 均得到 `ESC[1D ESC[J` 光标左移/清除序列。 |
| Comware V5 现场设备 | **NOT VERIFIED** | 仅有 V5 离线回放证据，未声称直连通过。 |
| Comware V9 现场设备 | **NOT VERIFIED** | 仅有 V9 离线回放证据，未声称直连通过。 |

原始日志及解析结果：

`...run4\direct-device-acceptance\summary.json`、`ssh-session.log`、`telnet-session.raw.bin`、各命令 `.raw.txt` 和 `*-result.json`。

现场后续步骤：分别接入已授权 V5/V9 设备，记录 `display version`、`display wlan ap`、`display wlan ap all`、`display wlan ap-group`；在同一命令行分别发送 `0x08` 和 `0x7F`，连续退格、整行删除、删除后重输、粘贴后编辑，并保存原始字节、终端画面和应用会话日志。检查会话日志不包含退格控制字符及自动翻页空格伪命令。

## 6. 数据影响与证据治理

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
EXTERNAL_PROTECTED_ROOT_TEMPORARILY_MODIFIED=1
EXTERNAL_PROTECTED_ROOT_RESTORED=1
```

本轮早期隔离 seed 参数错误曾短暂写入版本化保护根 `D:\NetConsoleData-124` 的 app 配置、demo 元数据、单库和 DXF；该根不是生产 Authority，但属于受保护外部数据根。已用备份恢复数据库和 app 配置，并将合成元数据/DXF移出该根。恢复证据保留在产品 worktree 的未跟踪验收目录 `test-data/NetConsole/_runs/external-data-remediation-20261209/`，未提交到产品仓库。

本轮未修改 `D:\NetConsoleData` 或 `D:\NetConsoleData-dev`，未删除任何数据库，未删除原始截图。大量 Electron/设备原始证据继续放在 Workspace `test-data`，不直接提交产品仓库。

## 7. PR 与交付状态

- 原产品分支：`codex-A/netconsole-wireless-org-ap-data`（PR 合并后远端分支已删除）
- 产品初始提交：`5ad41f81`
- 产品验收提交：`1484871b6b989cb6ced2b023b326a2449c0f3d43`，已推送至 `github/codex-A/netconsole-wireless-org-ap-data`，并已进入 `main` 的合并提交。
- 本报告交付信息修订：在 PR 合并后的 `main` 分支作为独立文档修订提交；不修改产品代码、不重新打开或回滚 PR。
- DevStatus 初始交接提交：`f7df5c1`；本轮正式审查状态同步提交：`5b12b26663899207bcab0258657b87f6a1c412ec`，均已推送至 `github/codex-A/20261209-wireless-org-ap-data-status`。
- PR #137 实际状态：`MERGED`，时间 `2026-12-09T14:36:07Z`，merge commit `280b4dd4970380e6b04741780b6f5c609e15d462`；原计划的 Open / Draft 状态已被外部状态改变。
- PR 描述已同步软件实现 PASS、现场设备 PARTIAL、数据安全字段、Actions 非全绿结果和证据入口。
- GitHub Actions：run `48322971740` 对产品 head `1484871b`；Electron job PASS，其余 Architecture、Main contract、Renderer、Docs/path、Baseline debt gate FAIL，Python regression 在核对时仍运行中；未宣称 GitHub CI PASS。
- Review：未发现已提交 review submission 或未解决 review thread。

剩余事项：

1. Comware V5/V9 现场设备直连仍需现场授权与设备可用性，当前保持 `NOT VERIFIED`。
2. PR 仍为 Draft，是否转 Ready、合并和最终现场签字由用户完成。
3. 本轮模拟器为 Comware V7.1.064，不能代表所有 H3C 型号和 V5/V9 行编辑差异。
