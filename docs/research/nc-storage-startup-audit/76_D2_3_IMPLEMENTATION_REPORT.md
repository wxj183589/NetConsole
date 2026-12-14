# D2.3｜真实运行性能、Electron 交互与旧 MESH 工作区实施报告

更新时间：2026-12-12

状态：`PARTIAL`

本报告只覆盖 NetConsole 旧版。真实数据只读运行使用：

```text
D:\NetConsoleData.pre-1.5.24-20261209
```

D2.1 的历史 HZL10 对照仍是：

```text
D:\NetConsoleData-Backup-1.5.23-20261208-2220\sites\hzl10
```

两者没有混用。Electron 运行时位于 Workspace 外的临时运行根，避免把真实数据、用户目录和运行锁写入源码仓库：

```text
D:\NetConsoleRuntime-dev\D2.3-hzdt-09-r7
D:\NetConsoleRuntime-dev\D2.3-nb12-r3
D:\NetConsoleRuntime-dev\D2.3-hzl10-r1
```

## 1. 本轮实施内容

### 1.1 只读真实快照启动

- 新增 `validate_storage_manifest_read_only()`，校验格式、Schema 和最低应用版本，但不回写 `storage-manifest.json`，也不因快照原始路径已搬迁而重绑定路径。
- `NETCONSOLE_DEV_REAL_DATA=1` 且 `NETCONSOLE_SITE_DATA_MODE=read_only` 时，活动局点设备库只使用 `mode=ro` 与 `PRAGMA query_only=ON`，跳过生产初始化、孤儿恢复和 AP Identity 写索引。
- Electron 启动日志增加 `storage_manifest_read_only_validated` 和细粒度启动阶段，便于区分进程启动、Backend ready、Renderer mounted、desktop interactive。

### 1.2 局点身份和缓存边界

- Site Manager 在只读快照模式使用显式 `NETCONSOLE_ACTIVE_SITE_ID`，稳定 ID 可通过 `site_registry.json` 解析到物理目录，不修改快照内配置。
- AC Management、Job Center、Ground、Device、Trackside AP 等期望局点校验统一通过 `same_site_reference()`，同时支持稳定 Site ID 与物理目录名，但不做模糊猜测。
- AC Query Service 和 Job Center Query Service 不再直接读取旧的 `app_config.current_site` 绕过 Site Manager。
- Electron `--real-dev` 启动器支持稳定 Site ID 到 `sites/` 下注册目录的安全解析，并拒绝注册表外路径。

## 2. 真实 Electron 运行结果

| 局点 | 数据规模 | 启动 interactive | 真实页面证据 | 状态 |
| --- | ---: | ---: | --- | --- |
| `hzdt-09` | 0.568 GiB；AC Link 2,315 | 约 3.996 s | Ground 归档可见；Syslog 无数据；MESH 无 AC Raw 页面来源 | `PASS`（启动/作用域）；模块差异按无数据处理 |
| `宁波地铁12号线` | 14.858 GiB；AC Link 160,156 | 约 4.034 s | Ground 归档可见；MESH 8 个来源、732,713 条链路记录；当前 Syslog 运行索引暂无记录 | `PASS`（启动/作用域/真实 MESH 展示） |
| `hzl10` | 23.447 GiB；AC Link 1,999,008 | 约 4.012 s | AC 页面 948 AP/933 在线；Ground 归档可见；旧 MESH 页面 0 个持久化来源 | `PARTIAL`（大数据 UI 与来源边界通过，旧 MESH 页面未触发写入型扫描） |

所有运行均通过真实 Electron 菜单点击进入页面；没有把直接 `page.goto()` 的 SPA harness 错误当作产品路由结论。运行过程中采集模式为 playback-only，日志明确记录 `GROUND_COLLECTION_DISABLED`。

## 3. 数据安全结论

- 未复制完整 Site、数据库或数据根。
- 未执行 Schema 修改、索引迁移、VACUUM、checkpoint、删除、采集配置修改或旧 MESH 导入扫描。
- 本轮代码路径对真实快照采用只读连接；原始 WAL/SHM 仍保留，历史来源未知，不将其归因于本轮。
- `PRODUCTION_DATA_MODIFIED=0`（本轮没有业务写入意图，未执行写入 API）；`DATABASES_REMOVED=0/0`。
- 由于源数据已有 WAL/SHM 且缺少 D2.1 前置文件快照，本报告不宣称“源目录全程零文件时间变化”；数据安全结论仍受历史 SHM 归因风险约束。

## 4. 未完成项

- 旧 `mr_raw_mesh` 的非空 v1/v2 Session 尚未获得可安全执行的只读回放入口；H4 A/B 等版本差异仍需独立 Adapter。
- 未在同一 Electron 进程内执行 A→B→A 长时站点切换、30 秒滚动 FPS、图表增量更新和取消响应基准。
- HZL10 Link 查询冷读约 313–318 ms 的索引/分段方案仍只在 candidate 方向保留，正式数据根未迁移。
- History V2 当前 Electron 页面展示的是 `SYNTHETIC / READ ONLY` 数据，未纳入真实业务通过结论。

