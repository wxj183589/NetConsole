# W330-02｜统一采集引擎增量审计

## 1. 基线与增量

当前 `nc-v2` 与 W329 基线完全一致：`9d2b3510358de1e63dd688dca97a763170a42bbb`，没有新增主线生产提交。因此本报告复核当前实际调用点，并保留 W328/W329 关于双控制面的结论。

## 2. 实际控制面调用关系

### Catalog Product 控制面

```text
Catalog Product route
 -> src/netconsole/backend/v2_persistent_catalog.py
 -> open_catalog_collection_scheduler()
 -> CollectionScheduler
 -> run_catalog_collection()
 -> owner/runtime adapter
 -> CollectionEngine/native writer
 -> Tasks + Raw receipt + Facts/Current/History
```

证据：

- `src/netconsole/backend/v2_persistent_catalog.py:721-738` 创建一个 `CollectionScheduler`。
- `src/netconsole/backend/v2_persistent_collection_admission.py:69-84` 创建/关闭调度器。
- `src/netconsole/backend/v2_persistent_collection_admission.py:140-200` 使用 job id、admission、future 和 owner callback。
- `src/netconsole/backend/v2_persistent_catalog.py:1348-1382` 将 FIT-AP optical、switch、MR/MESH、AC resource、diagnostic 等 route 绑定共享 Catalog scheduler。
- `src/netconsole/core/v2_collection_engine.py` 提供 Raw receipt 校验、持久化与执行协调。

### Electron Desktop/Ground 控制面

```text
electron_runtime.build_app()
 -> api.main.create_app(RuntimeMode.DESKTOP)
 -> build_ground_runtime()
 -> GroundUnattendedSupervisor
    -> GroundTaskScheduler
    -> DeepMrCollectionScheduler
    -> HeartbeatSupervisor / SyslogUdpReceiver / Ground workers
```

证据：

- `src/netconsole/backend/electron_runtime.py:237-289` 正式 Electron backend 通过 `create_app(RuntimeMode.DESKTOP)` 构造应用。
- `src/netconsole/backend/api/main.py:768-817` 构造 Ground supervisor。
- `src/netconsole/backend/api/main.py:850-884` 启动 Ground heartbeat 与 supervisor。
- `src/netconsole/services/ground_unattended/supervisor.py:155-168` 显式构造 `GroundTaskScheduler` 与 `DeepMrCollectionScheduler`。
- `src/netconsole/services/ground_unattended/supervisor.py:358-392,1553` 使用 Ground 自己的 submit/run_once 队列；`:2374-2379,2985-2990` 由 deep scheduler 独立 tick/stop。

`GroundTaskScheduler` 不是 `CollectionScheduler` 的别名，`DeepMrCollectionScheduler` 也不通过 Catalog scheduler 创建。代码没有给出一个覆盖两者的唯一 owner registry 或统一生命周期证明。

## 3. 生命周期状态

| 能力 | Catalog 证据 | Ground 证据 | W330 状态 |
| --- | --- | --- | --- |
| 启动/接纳 | `CollectionScheduler.submit`、Catalog admission | Ground `start`、`GroundTaskScheduler.submit` | PARTIAL |
| 重复派发保护 | Catalog job id/owner token、scheduler dedupe | Ground scheduler `dedupe_key`，deep operation recovery | PARTIAL |
| 单源停止 | owner `request_shutdown`、exact task cancel | supervisor/deep scheduler 自有 stop/finalize | PARTIAL |
| 全局停止 | Catalog `request_shutdown` 汇总 finite owners and scheduler | `GroundUnattendedSupervisor.close` 另行关闭 Ground resources | PARTIAL |
| 排空 | Catalog probe 将未确认保留为 `DRAIN_UNCONFIRMED` | Ground Syslog/deep scheduler 各自结果 | PARTIAL |
| 异常退出恢复 | resident/runtime admission 和 Raw/Tasks contract | Ground `recover`、deep operation recovery | PARTIAL |
| Raw-first | Catalog `CollectionEngine`/receipt path | Ground repository/raw/archive path | PARTIAL |
| Windows 资源释放 | 代码有 shutdown probe | 无本轮原生运行记录 | NOT VERIFIED |

## 4. 重要代码证据

Catalog 停止探针在 `src/netconsole/backend/v2_persistent_catalog.py:3844-3979` 分别计算 Syslog、Heartbeat、FIT-AP optical、switch、AC resource、MR/AC Mesh 等 owner 的 drain 状态，并在 `:3940-3968` 对 active/pending scheduler、runtime guard 和各 owner 做门禁。该逻辑证明 Catalog 自己有较完整的 drain gate，但不证明 Ground scheduler 的状态也进入同一 gate。

Electron backend 在 `src/netconsole/backend/electron_runtime.py:776-808` 会因为 `DRAIN_UNCONFIRMED` 返回失败；这是正式宿主层的失败保护代码，但当前没有运行日志证明其对 Ground + Catalog 全部来源都生效。

## 5. 缺口与最小修复建议

### COLLECTOR-001｜P1：控制面唯一性未证明

复现/核验方式：在正式 Electron 入口同时启用 Ground 和 Catalog 业务，记录同一来源的 owner、task/session/generation 和 stop token；确认它们是否进入同一 registry。当前源码检查显示二者构造不同 scheduler。

建议：先冻结 source/action ownership matrix；把 resident listener、有限采集和纯编排分开。若 Ground 只是编排，应禁止其直接拥有有限采集；若它确实是 owner，则必须由同一生命周期 registry 见证。

### COLLECTOR-002｜P1：跨控制面 drain/recovery contract 未证明

当前 Catalog 用 `DRAIN_UNCONFIRMED`，Ground 使用 supervisor/deep scheduler 自有状态和 `RuntimeError`。建议建立统一结果见证，不要把任何一个局部 `STOP_REQUESTED` 或 `close()` 返回当作全局成功。

### COLLECTOR-003｜P1：没有当前主线 Product smoke 证据

仓库有 `tests/test_v2_product_runtime_syslog.py`、Electron integration tests 和 Ground tests，但本轮 pytest 不可用，且没有 Windows/Product 运行输出。本轮状态为 `NOT VERIFIED`，不是 FAIL 代码判定。

## 6. 不重复开发

当前已有 `CollectionScheduler`、Catalog owner、Raw receipt 和 shutdown probe，不应再新建第二个 Catalog scheduler。ROG 需要解决的是 Ground/Catalog ownership contract 和 Product 证据，不是复制现有调度器。
