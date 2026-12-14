# 06 启动调用图

## 主链路

```mermaid
sequenceDiagram
  participant E as Electron Main
  participant B as Python Backend
  participant A as create_app()
  participant D as devices.db
  participant G as Ground runtime
  participant R as Renderer

  E->>E: app.ready / StartupTimeline
  E->>B: spawn Backend + session token
  B->>B: paths_resolving / lock / storage manifest
  B->>B: listener_bound
  B->>A: application_building
  A->>A: upgrade recovery
  A->>D: resolve active site + initialize database
  D-->>A: schema/compatibility/index ready
  A->>G: construct Ground repository/supervisor
  G->>D: AP Identity service/index
  A-->>B: application_built / listener_ready
  B-->>E: health/handshake
  E->>B: runtime-context
  E->>R: navigation_started / loadURL
  R-->>E: dom-ready / mounted / interactive
```

## Electron Main

- `apps/desktop_electron/src/main/index.ts:326` 启动 `StartupTimeline`，只有 `NETCONSOLE_ELECTRON_STARTUP_PROFILE=1` 才启用详细阶段日志。
- `:668-738` 等待 `startBackendWithSiteRecovery()`，随后读取 `/api/v1/sites/runtime-context`、设置 session cookie、恢复窗口状态，再标记 `renderer.navigation_started`。
- `:1531-1566` 标记 `renderer.mounted`、`desktop.interactive` 并输出 performance summary。
- `startup-timeline.ts:72-74` 当前核心 summary 是 Backend health、Renderer ready/interactive 和 total；它没有天然拆出 Python 每个 repository 的耗时。

## Python Backend

`electron_runtime.py:249-324` 的顺序为：PathResolver、data environment、instance lock、storage manifest、listener bind、`build_app()`、application built/listener ready、Uvicorn server。`NETCONSOLE_STARTUP_SQL_PROFILE=1` 只在 app build 期间提供聚合 SQL profile，并非所有文件/目录 I/O profile。

## `create_app()` 关键阻塞段

`src/netconsole/backend/api/main.py:388-470`：

1. 准备启动环境和日志；
2. 恢复未完成数据库升级；
3. 解析 active site；
4. 初始化 Task/Traffic/AC/MESH/Online MR/设备等 application services。

`_current_site_name()` 和 `_initialize_active_site_database()`（约 `:2430-2559`）在应用完整返回前触发活动 `devices.db` 初始化、孤儿 collect-run 恢复和 `ApIdentityQueryService.ensure_index("backend_startup")`。这使数据库和索引 I/O 直接处在 Backend ready 之前。

## Ground 分支

`build_ground_runtime()`（约 `api/main.py:621-681`）创建 `GroundUnattendedRepository`、一个 AP Identity `Database`，再创建第二个 site `Database` 给 AC/Device repositories，并构造 `GroundUnattendedSupervisor`。Supervisor 构造（`supervisor.py:105-176`）同步调用 `ensure_index("ground_unattended_startup")`；`start()` 本身才创建后台线程（约 `:257-267`）。因此“后台 heartbeat 线程”不等于“Ground 构造没有启动 I/O”。

Quick Ping 的 `_cleanup_stale_parts()` 和 `_restore_runs()` 位于 `QuickPingService` 初始化中；恢复完成后才进入后续 runtime lifecycle。Heartbeat 的部分 raw suffix replay 在工作线程中，但当 `unattended_priority` 参与 ready 策略时仍需单独测量是否影响 health/interactive。

## 未覆盖的阶段

当前 instrumentation 尚未独立计量：Python import、每个服务构造、`Database.initialize` 各分支、Quick Ping manifest 数量/字节、AP Identity index 行数、Ground 首 tick、MESH catalog backfill、Online MR metadata 扫描、磁盘读字节和锁等待。因此下文瓶颈排序是静态风险排名，不是精确时间归因。

