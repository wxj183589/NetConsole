# W328-01｜统一采集引擎最新主线增量审计

状态：**PARTIAL**

## 1. 增量范围

比较对象：

- W325–W327 审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 用户指定候选 SHA：`3ace2693f1a05231feac9c35976a32c3235f1d89`
- 当前远端 `origin/nc-v2`：仍为 `9d2...`

`9d2...` 是 `3ace...` 的祖先，但 `3ace...` 未进入当前远端 `nc-v2`。从 `9d2..3ace` 的变更中，以下统一采集核心文件均未改变：

- `src/netconsole/core/v2_collection_scheduler.py`
- `src/netconsole/core/v2_collection_engine.py`
- `src/netconsole/backend/v2_persistent_collection_admission.py`
- `src/netconsole/backend/v2_persistent_catalog.py`
- `src/netconsole/backend/v2_persistent_catalog_child.py`
- `src/netconsole/services/ground_unattended/supervisor.py`
- `src/netconsole/services/ground_unattended/task_scheduler.py`
- `src/netconsole/services/ground_unattended/deep_scheduler.py`
- `src/netconsole/backend/api/main.py`
- `src/netconsole/backend/api/router.py`
- `src/netconsole/backend/v2_product_runtime_syslog.py`

因此 W325 对“Catalog 骨架存在、Ground 并行控制面存在、真实执行证据不足”的结论在当前正式主线保持不变。

## 2. 实际 Product 调用关系

### Catalog 控制面

```text
Product Catalog route
  -> src/netconsole/backend/v2_persistent_catalog.py
  -> open_catalog_collection_scheduler()
  -> CollectionScheduler.submit()
  -> run_catalog_collection()
  -> CollectionEngine.execute()
  -> Raw receipt / Facts / Current / History projection
```

证据：

- `src/netconsole/backend/v2_persistent_collection_admission.py:69-190`
- `src/netconsole/core/v2_collection_scheduler.py:61-300`
- `src/netconsole/backend/v2_persistent_catalog.py:721-738,1348-1352,2251-2297`
- `src/netconsole/core/v2_collection_engine.py`

### Ground 控制面

```text
Electron desktop create_app
  -> app.include_router(api_router)
  -> ground_unattended_router
  -> GroundUnattendedApplicationService
  -> GroundUnattendedSupervisor
     -> GroundTaskScheduler
     -> DeepMrCollectionScheduler
     -> HeartbeatSupervisor / SyslogUdpReceiver / Ground collectors
```

证据：

- `src/netconsole/backend/api/router.py:36,142`
- `src/netconsole/backend/api/main.py:768-839,854-882,1890`
- `apps/desktop_renderer/src/router/routes.ts:31-34`
- `apps/desktop_renderer/src/api/groundUnattended.ts:20-190`
- `src/netconsole/services/ground_unattended/supervisor.py:109-177,273-307`
- `src/netconsole/services/ground_unattended/task_scheduler.py:38-137`
- `src/netconsole/services/ground_unattended/deep_scheduler.py:58-238`

`GroundTaskScheduler` 是自己的 bounded queue/dedupe/task state，并由 Supervisor tick 执行 `run_once`；`DeepMrCollectionScheduler` 自己持有 stop executor、operation allocation 和 recovery。它们不是 `CollectionScheduler` 的别名。

## 3. 生命周期裁决矩阵

| 能力 | Catalog 证据 | Ground 证据 | 当前判断 |
|---|---|---|---|
| 启动/接纳 | `CollectionScheduler.submit`、exact job id、resource admission | `GroundTaskScheduler.submit`、Supervisor `start`/tick | **PARTIAL**：两套 admission 语义并存 |
| 单源停止 | exact ticket/owner cancel；Catalog owner shutdown | Supervisor/deep scheduler 另有 stop/force-stop | **PARTIAL**：跨控制面不一致性未证明 |
| 全局停止 | Catalog `request_shutdown` 汇总 owner，并由 child probe | `GroundUnattendedSupervisor.close` 自己清理 deep/heartbeat/syslog | **PARTIAL**：没有单一权威证明 |
| 排空 | `DRAIN_UNCONFIRMED`、active/pending probe | Ground 自有 stop/finalize 状态 | **PARTIAL**：Ground 状态未映射为 Catalog 的统一 drain contract |
| 异常恢复 | resident plan journal、launch/generation/cycle | Ground `recover`、deep operation recovery | **PARTIAL**：恢复域和身份合同未统一核对 |
| Raw-first | `CollectionEngine` 与 Catalog receipt | Ground 业务拥有自己的 repository/raw/archive 路径 | **PARTIAL**：跨域证据边界未被 Product smoke 证明 |
| 资源释放 | `shutdown_resources_released`、Catalog child loop | Ground Syslog/ARP/heartbeat/deep executor close | **NOT VERIFIED**：无 Windows socket/thread/handle 证据 |

## 4. 十类业务增量状态

| 业务 | 当前状态 | 依据 |
|---|---|---|
| AC / AC 光衰 | **PARTIAL** | Catalog `ac_resource_owner` 存在；Ground AC/mesh 也由 Supervisor 参与，未证明唯一 owner |
| FIT-AP 光衰/无线资源 | **PARTIAL** | `ProductFitApOpticalOwner` 绑定 Catalog scheduler；身份仍是旧 `devices.device_id` |
| 轨旁 AP 光衰 | **PARTIAL** | Catalog finite owner 路径存在；D194 不在当前远端主线 |
| 交换机/LLDP | **PARTIAL** | switch owner/admission 存在；真实 SSH 与停止释放未执行 |
| Online MR/MESH | **PARTIAL** | Catalog 侧 owner 与 Ground deep scheduler 并存 |
| Offline MESH | **PARTIAL** | `CollectionMode.OFFLINE_REPLAY` 可直接执行；这不是在线统一调度的证据 |
| Syslog TCP/UDP | **PARTIAL** | ProductRuntimeSyslog 与 Ground Syslog/Integer ingress 并存 |
| Quick Ping | **PARTIAL** | Catalog owner 与 Ground/`CollectionEngine` consumer 并存 |
| Heartbeat | **PARTIAL** | Catalog heartbeat owner 与 Ground HeartbeatSupervisor 并存 |
| 其他有限 SSH/Telnet | **PARTIAL** | Catalog finite admission 存在；terminal/config/network tool owner 边界未统一验收 |

当前十类业务 `FULL=0`。这表示接管证据不足，不表示对应代码全部缺失。

## 5. `3ace...` 候选增量的正确口径

`3ace...` 相对 `9d2...` 新增/修改了若干业务修复和测试，包括：

- `tests/test_v2_product_close_failure.py`
- `tests/test_v2_fit_ap_cross_device_address_replay.py`
- B215/B216 提案文档
- D18/D19 fixtures/tests
- H3C、offline MESH、trackside、vehicle history 等修复/测试

但它没有修改上述 Collection/Ground 核心控制面文件，且当前 `origin/nc-v2` 未指向它。因此这些内容只能标为候选提交证据，不能用来升级正式主线状态。

## 6. 结论与 ROG 任务

1. **P1**：给 Ground API action 建立唯一 ownership 表，明确是 Catalog Scheduler、resident listener 还是纯历史/编排，不允许同一 source 被两套控制面接纳。
2. **P1**：用正式 Electron Product smoke 记录十类业务的 Task/Session/Generation/Raw receipt/Facts/Current/History。
3. **P1**：Windows 下验证 Syslog TCP/UDP、writer、SSH/Telnet、线程、文件句柄和进程退出/重绑定。
4. **P1**：确认 `3ace...` 中 A189 等候选提交是否集成；未集成前保持旧主线证据缺口。

统一采集引擎在当前主线只能判 **PARTIAL**，不能判 PASS。
