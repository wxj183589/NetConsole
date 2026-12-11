# NetConsole Phase5 最终验收

更新时间：2026-12-11
基线：`github/main` / `be137b9de6e526e7f9fd50900587cb8940d4dde5`

本报告只覆盖本阶段推进的 #138、#139、#140、#143。#141/#142 不安排新增设备、
虚拟机、外部资源或开发任务，既有代码、PR、报告和历史记录保持不变。

## 最终矩阵

| 专项 | 最终状态 | Commit / 测试 | PR | 剩余问题 |
| --- | --- | --- | --- | --- |
| #138 CI | PASS | `3bb1eee5`；Run `48593821703`；Python 6348 passed；Renderer 257 files / 1863 tests | [PR #138](https://github.com/wxj183589/NetConsole/pull/138)，closed / merged | 无本阶段遗留；未擅自合并其他 PR |
| #139 AP 归属 | PARTIAL | `f8c0d0e0`；Run `48656602150` 8/8 success；定向自动归属 8 passed；805 条关系复核通过 | [PR #139](https://github.com/wxj183589/NetConsole/pull/139)，Ready for Review / mergeable | 67 条 `AC_FIT_AP_INFO_MISSING` 仍缺权威 AC/FIT-AP 身份；不猜测、不创建关系 |
| #140 Task DB | PARTIAL | `f9fe08f5`；定向存储/基准/profile `15 passed`；Ruff PASS；隔离端到端、Blob 和并发基准完成 | [PR #140](https://github.com/wxj183589/NetConsole/pull/140)，Draft；本 head 暂无 CI run | 4 条孤立历史 result 待授权评估；真实设备任务详情/日志/结果链路和精确 page-read bytes 未验证 |
| #143 AP 设计/Excel/WPS | PARTIAL | `28f6c16b`；308 passed、1 skipped、2 warnings；Electron 1920×1080/2K 截图已保存 | [PR #143](https://github.com/wxj183589/NetConsole/pull/143)，closed / merged | 原始 190-AP 工作簿未找到；Excel/WPS 打开、另存、重开未验证；工程资料仍缺 |

## #138 与主线稳定性

当前本地 `main` 与 `github/main` 均为 `be137b9d`。#138 head
`3bb1eee5` 与 #143 merge commit `11552e91` 均在主线祖先链；本轮没有覆盖远端
main、force push 或合并未授权 PR。#139 仍未合并，#140 仍未合并且保持 Draft。

## #139 HZL10 AP 归属

只读读取 `D:\NetConsoleData-dev\sites\hzl10\db\devices.db`：

- 805 条 `ap_physical` current relation 唯一；标准化 AP MAC 805 个唯一，均为 12 位；
  全部 `ownership_mode=auto`、`source=exact_mac`，重复交换机端口 0，多 AC 0。
- 805 个 AP UUID 均能唯一映射到 `ac_fit_ap_resources`；MAC 和序列号一致；AC、交换机、
  站点节点均有权威记录，候选中的交换机/端口/站点关系一致。
- History 805、Audit 805，均为一次 create；重复同步新增历史 0。人工维护关系保护由
  定向测试覆盖，未对 Authority 写入。
- 67 条 CSV 逐条保留 AP 名称、MAC、站点、交换机、端口、缺失字段和补录要求；全部为
  `AC_FIT_AP_INFO_MISSING`。当前资料不足以安全补录 AC，不创建虚假关系。
- Electron 组织结构页真实读回：线路设备 34、车站 27、站间区间 26、车辆段 2、停车场 0、
  关联异常 0。截图：
  `reports\acceptance\phase4-20261211\electron-organization-hzl10.png`。

## #140 Task DB 性能与可靠性

真实来源 `D:\NetConsoleData-dev\sites\hzl10\db\db.zip` SHA-256：
`CD1CB4B716CEE42C85F9138EE8250B0C0382E26B399D8879720E10924823832`。
隔离样本含 1,423 snapshots、110 events、346 results、346 blobs；完整性 `ok`、外键
检查 0，346/346 Blob 通过解压、摘要和字节数校验。

代码收口：

- 新增 Task Center 实际日期/状态筛选使用的
  `idx_task_snapshots_visible_status_created_updated`。
- 保留显式 `site_name/task_type/status` Repository 查询索引。
- 保留 Blob-first、SQLite 和原有 retention；不迁移 PostgreSQL/MySQL，不执行 VACUUM。

隔离基准（30 次请求；结果读取 8 次；毫秒级端到端链路）：

| 指标 | 优化前 P95 | 优化后 P95 |
| --- | ---: | ---: |
| 首次任务列表 | 1.918 ms | 1.972 ms |
| 多条件筛选 | 1.942 ms | 1.933 ms |
| 任务详情 | 5.989 ms | 6.220 ms |
| 执行日志分页 | 1.025 ms | 0.931 ms |
| 任务结果读取 | 48.982 ms | 48.449 ms |

小样本结果以“近似持平/小幅改善”记录，不宣称普遍加速。SQLite 并发隔离候选显示
WAL 的读侧 P95/P99 为 `0.391/2.680 ms`，DELETE journal 为 `11.590/78.171 ms`；
本轮未修改正式库 journal、WAL/SHM 或锁策略。另发现 4 条无 snapshot/event/tombstone
的历史 result，只登记，不删除。

详细数据见 [TASK_DATABASE_PERFORMANCE_FINAL_REPORT.md](TASK_DATABASE_PERFORMANCE_FINAL_REPORT.md)。

Electron Task Center 已有实际列表页读回；由于设备过滤样本为 0，真实设备任务详情、
日志和结果链路为 `NOT VERIFIED`。没有可按 SQLite 文件精确分解的 page-read bytes
计数器，报告不把代理指标冒充精确读量。

## #143 AP 设计、Excel/WPS

- 已保留真实 Electron 截图：
  `reports\acceptance\phase4-20261211\electron-ap-design-1920x1080-hzl10.png`、
  `electron-ap-design-2560x1440-hzl10.png`。
- 当前工作区没有可确认的原始 190-AP 工作簿；测试生成的 xlsx 不用于真实资料验收，
  因此历史几何回归保持 `SKIPPED`。
- 本机发现 Excel 与 WPS 可执行文件，但目标工作簿缺失，本轮未执行打开、中文显示、15 列、
  分类统计、筛选/冻结、另存为和重开读回，均为 `NOT VERIFIED`。
- 昌达出入线、915 运营名称、36 个库内/过渡点位仍缺权威工程资料；不编造，不阻断已完成
  软件功能验收。

## 安全标记

```ini
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
PRODUCTION_WAL_SHM_MODIFIED=0
HKLM_MODIFIED=0
UNAUTHORIZED_DEVICE_WRITES=0
```

本轮未删除数据库、未清理 WAL/SHM、未执行生产 VACUUM、未修改 HKLM、未执行未经授权
的设备写操作，也未修改 `D:\study` 根级 Git 历史或清理其他 Worktree。
