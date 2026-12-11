# NetConsole Phase4 专项验收

更新时间：2026-12-11（Asia/Shanghai）
基线：`github/main@be137b9de6e526e7f9fd50900587cb8940d4dde5`
范围：仅 #138、#139、#140、#143。#141/#142 本轮不安排新增设备、虚拟机、外部资源或开发任务。

## 交付矩阵

| 专项 | 最终状态 | Commit | 测试 | PR | 剩余问题 |
| --- | --- | --- | --- | --- | --- |
| #138 CI | `PASS` | PR head `3bb1eee5`；主线 `be137b9d` | Run `48593821703`：Python 6348 passed；Renderer 257 files / 1863 tests passed；blocking jobs PASS | #138 closed / merged | 无本轮 CI 交付阻塞；不再执行 Ready 操作 |
| #139 AP 归属 | `PARTIAL` | `f8c0d0e0` | HZL10 只读复核 805 条；新增审查回归 12 passed；相关收集/身份/设备测试 71 passed；Ruff PASS；Electron 组织结构页实际读回 PASS；Run `48656602150`：8/8 Job success，Python `6352 passed` | #139 open / Ready for Review；旧 3 条 Review Thread 已 resolved；未合并 | 已修复跨交换机候选、稳定站点 ID 和重复历史写入；67 条缺少权威 AC/FIT-AP 身份资料，仍待用户最终验收 |
| #140 Task DB | `PARTIAL` | `180db205` | 真实 `db.zip` 隔离样本；定向回归 172 passed, 1 warning；Ruff PASS；Electron Task Center 首次加载/切页实际读回 | #140 open / Draft；当前 head 当时无新 CI run；无 Review/Thread | 设备任务为空导致详情/日志/结果分页未覆盖；逐查询读量、并发锁等待、多局点未验证 |
| #143 AP 设计/Excel | `PARTIAL` | PR head `28f6c16b`；主线 `be137b9d` | 308 passed, 1 skipped, 2 warnings；Electron AP 设计页实际读回；原始 190-AP 工作簿 skipped 保留 | #143 closed / merged | Electron 编辑/发布/恢复未写入验证；Excel/WPS 原生打开/保存/重开未验证；原始工程资料缺口仍在 |

## #139 HZL10 自动 AP 归属

开发 Authority `D:\NetConsoleData-dev\sites\hzl10\db\devices.db` 只读复核结果：

- 当前 `ap_physical` 关系 805 条，唯一关系 ID、唯一实体 ID、唯一 AP MAC、唯一交换机+端口；空交换机/端口 0。
- `ownership_mode=auto`、`source=exact_mac`、`status=current` 均为 805；历史 805，审计 805，重复同步新增历史 0。
- 805 条均能精确关联 AC Identity；多 AC 0，最大 AC 资源数 1；MAC 标准化后与 AC/FIT-AP 资源一致。
- 当前开发库没有人工 `ap_physical` 样本；人工关系不被覆盖由隔离定向测试覆盖，不能冒充真实人工冲突数据。
- 新增审查修复：设备范围同步在判断归属时补齐局点内同一 AP 的其他当前 LLDP 候选；稳定站点 ID 仅来自 `station_device_affiliations()`，缺失或冲突时保持未确认；持续缺失的 historical 关系保留首次 `last_missing_at`，不重复新增 history/audit。
- 67 条未匹配均为 `AC_FIT_AP_INFO_MISSING`，不猜测所属 AC，不自动创建虚假关系。
- Electron `--real-dev` 只读启动成功，组织结构页实际读回杭州地铁 10 号线：线路设备 34、车站 27、站间区间 26、车辆段 2、停车场 0、关联异常 0。

完整清单：

```text
D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\unmatched-lldp-20261211.csv
D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\unmatched-lldp-authority-enrichment-template-20261211.csv
```

两份 CSV 均为 67 条数据行。补录模板要求提供权威 AC UUID、AP UUID、AP 名称、AP MAC、序列号、站点、来源时间和操作人；资料缺失期间保持未匹配状态。

## #140 Task 数据库

用户提供的 `D:\NetConsoleData-dev\sites\hzl10\db\db.zip` 已核验：

```text
db.zip SHA256=CD1CB4B716CEE42C85F9138EE8250B0C0382E26B399D8879720E10924823832
分析对象=tasks.db
tasks.db SHA256=99499D442448636353B177B8173488C7E995AF48DF5967166CDCD88D30BA608D
大小=148697088 bytes / 141.81 MiB
```

仅提取 `tasks.db` 到 Workspace 隔离目录。样本为 10 tables / 18 indexes，`task_snapshots=1423`、`task_events=110`、`task_results=346`、`task_result_blobs=346`；`integrity_check=ok`、外键错误 0。新增复合索引并下推可安全下推的筛选条件；没有迁移 PostgreSQL/MySQL，没有执行 VACUUM，没有修改 Authority。

查询级前后测量（同一隔离样本、预热 10 次、正式 200 次）：

| 指标 | 优化前 | 优化后 | SQL 次数 |
| --- | ---: | ---: | ---: |
| 首次任务列表 | 0.0112 ms | 0.0112 ms | 1 → 1 |
| 多条件筛选 | 0.0080 ms | 0.0047 ms | 1 → 1 |
| 任务详情 | 0.0020 ms | 0.0020 ms | 1 → 1 |
| 日志分页 | 0.0157 ms | 0.0157 ms | 1 → 1 |
| 任务结果读取 | 0.0413 ms | 0.0402 ms | 1 → 1 |

这些是 SQLite 查询级数据，不是 Electron 端到端延迟。Electron 任务中心实际打开完整页面，但当前 `device_only` 过滤下显示任务总数 0、暂无任务记录；工作台摘要同时显示 13 条成功的后台任务。因此列表页/筛选控件可读回，详情、执行日志和结果分页没有可用设备任务样本，不能标记 PASS。逐查询数据库读取量、并发锁等待和多局点查询未测量，均保持 `NOT VERIFIED`。

## #143 AP 设计与 Excel/WPS

软件契约和定向自动化测试已通过；原始 190-AP 工作簿未提供，历史几何测试保留 `skipped / NOT VERIFIED`，没有使用模拟工作簿冒充验收。Electron 真实开发数据页已实际打开：AP 布点设计 V3 已发布，设计点位 74（左线 37、右线 37），并在 1920×1080 视口执行缩放/适应宽度/重置视图操作；截图如下：

```text
D:\study\NetConsole-Workspace\reports\acceptance\phase4-20261211\electron-real-dev-hzl10-final.png
D:\study\NetConsole-Workspace\reports\acceptance\phase4-20261211\electron-organization-hzl10.png
D:\study\NetConsole-Workspace\reports\acceptance\phase4-20261211\electron-ap-design-1920x1080-hzl10.png
D:\study\NetConsole-Workspace\reports\acceptance\phase4-20261211\electron-ap-design-2560x1440-hzl10.png
D:\study\NetConsole-Workspace\reports\acceptance\phase4-20261211\electron-task-center-full-hzl10.png
```

1920×1080 截图仍可见画布横向滚动和部分密集标签裁切；折返线/存车线工程定位显示待完善。编辑入口会创建草稿并触发确认，本轮已取消，未对真实开发数据写入。Excel 未安装；WPS 可执行文件存在但当前会话未形成可控的原生打开/另存为/重开证据。因此 Excel/WPS 保存读回、草稿发布和历史恢复仍为 `NOT VERIFIED`。WPS 云/API 同步不在本专项范围。

既有工程资料缺口继续保留，不自行编造：昌达出入线点位、915 运营名称、36 个库内及过渡点位，以及正式站名/公里标控制资料。

## 安全标记

```ini
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
HKLM_MODIFIED=0
UNAUTHORIZED_DEVICE_WRITES=0
```

本报告不授权合并 PR。#138/#143 已经是远端既有合并状态；#139 保持 Ready for Review，#140 保持 Draft，由用户决定最终集中验收和合并。
