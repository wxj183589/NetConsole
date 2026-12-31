# W325｜统一采集引擎独立审计

状态：**PARTIAL**（源码链路可核对；Product/Electron/Windows 实际执行证据不足）

## 1. 审计基线

- 仓库：`wxj183589/NetConsole`
- 分支：`nc-v2`
- 实际远端 HEAD：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 本审计 worktree：`cw/w325-w327-latest-mainline-audit`
- 用户提供的 `cc3063967381ad9603ef76c0c6391deb5fa0f115` 不是本次读取到的远端 HEAD，未用它推导结论。
- W313 报告也绑定 `9d2b351...`，因此本轮是针对同一源码基线的聚焦复核，不把 W313 旧结论当作新的执行证据。

没有修改生产代码、测试代码、Schema、数据库或 V1 资产。

## 2. 核心结论

当前主线具备一个可识别的 V2 Catalog 采集控制面：

```text
Product API / v2_persistent_catalog
  -> open_catalog_collection_scheduler()
  -> CollectionScheduler.submit()
  -> run_catalog_collection()
  -> CollectionEngine.execute()
  -> Raw-first receipt / Facts / Current / History consumers
```

证据位置：

- `src/netconsole/backend/v2_persistent_catalog.py:728-738, 2251-2297, 3829-3942`
- `src/netconsole/backend/v2_persistent_collection_admission.py:69-190`
- `src/netconsole/core/v2_collection_scheduler.py:61-300`
- `src/netconsole/core/v2_collection_engine.py`
- `src/netconsole/backend/v2_persistent_catalog_child.py:2285-2384`

但是，正式 Electron Backend 仍然同时构造另一套 Ground 控制面：

```text
Electron -> backend.api.main.create_app(RuntimeMode.DESKTOP)
  -> app.include_router(api_router)
  -> /api/rail-transit/ground-unattended
  -> GroundUnattendedSupervisor
      -> GroundTaskScheduler
      -> DeepMrCollectionScheduler
      -> HeartbeatSupervisor / SyslogUdpReceiver / Ground collectors
```

证据位置：

- `src/netconsole/backend/api/router.py:36,142`
- `src/netconsole/backend/api/main.py:768-839, 854-882, 1890`
- `src/netconsole/services/ground_unattended/supervisor.py:109-177, 273-307, 1547-1553, 2371-2413`
- `src/netconsole/services/ground_unattended/task_scheduler.py:38-137`
- `src/netconsole/services/ground_unattended/deep_scheduler.py:58-238`
- `apps/desktop_renderer/src/router/routes.ts:31-34`
- `apps/desktop_renderer/src/api/groundUnattended.ts:20-190`

这不是单纯的“文件残留”：路由、Renderer、桌面 App 创建路径均存在。当前仍不能仅凭源码证明它与 Catalog 采集的所有目标重复，也不能证明其全部执行器绕过 `CollectionScheduler`；因此本报告将其定为 **P1 并行生命周期/BYPASS 候选，需 ROG 进行边界决策**，而不是直接判成已确认的全部旁路。

## 3. 十类业务接管矩阵

| 业务 | 正式入口/主要实现 | 统一 Scheduler 证据 | 独立生命周期风险 | 状态 |
|---|---|---|---|---|
| AC 管理及 AC 光衰 | `ac_management_router.py`；Catalog `ac_resource_owner` | Catalog 通过 `open_catalog_collection_scheduler` 注册 owner | Ground AC basic/mesh 另有 Supervisor 路径，职责交叉未验证 | **PARTIAL** |
| FIT-AP 光衰及无线资源 | `ac_management_router.py`；`ProductFitApOpticalOwner`；`fit_ap_*` routes | `v2_persistent_catalog.py:1348-1352` 将 owner 绑定到 Catalog scheduler | 当前身份仍回指 `devices.device_id`；Ground AP 资源路径另有消费者 | **PARTIAL** |
| 轨旁 AP 光衰 | `trackside_ap_business_router.py`；Catalog 相关 finite owner | Catalog finite owner / admission 可见 | D194 未进入当前主线，代次隔离的生产集成状态不足 | **PARTIAL** |
| 交换机管理及 LLDP | `switch_lldp_v2.py`；Catalog switch owners | `v2_persistent_catalog.py:721-728,1348+` | 真实 SSH、停止、资源释放没有本轮运行证据 | **PARTIAL** |
| MESH/MR 在线采集 | `online_mr_router.py`、Ground 页面；`mr_mesh_owner`/`DeepMrCollectionScheduler` | Catalog 侧存在 owner；Ground 侧有独立 deep scheduler | Electron 可达的 Ground supervisor 使用独立调度/停止控制面 | **PARTIAL / BYPASS 候选** |
| MESH/MR 离线分析 | `mesh_analysis_router.py`、Ground replay | `CollectionEngine` 的 `OFFLINE_REPLAY` 直接执行；非在线采集调度 | 离线 replay 不是统一在线 Scheduler 的证明；原始 Raw 与 Product 入口闭环未执行 | **PARTIAL** |
| Syslog TCP/UDP | Ground route、`ProductRuntimeSyslog`、`SyslogUdpReceiver` | Product Catalog 有 resident/runtime owner | Ground `SyslogUdpReceiver`/`integer_syslog_ingress` 与 ProductRuntimeSyslog 并存；TCP/UDP socket 释放无 Windows 证据 | **PARTIAL / BYPASS 候选** |
| Quick Ping | Ground route、Catalog finite/runtime owner、`quick_ping_v2.py` | Catalog owner 可进入 shared scheduler | Ground Quick Ping 直接持有 `CollectionEngine`，是否与正式 Catalog 任务合并未证明 | **PARTIAL / BYPASS 候选** |
| Heartbeat | Ground `HeartbeatSupervisor`、`heartbeat_v2.py`、Catalog heartbeat owners | Catalog 侧有 heartbeat owner | Ground supervisor 直接启动 heartbeat 线程/调度，正式产品边界与 Catalog 关系未闭合 | **PARTIAL / BYPASS 候选** |
| 其他有限 SSH/Telnet 任务 | `run_catalog_collection`、terminal/config/network routes | Catalog finite collection 明确使用 scheduler admission | 终端、配置和网络工具是独立任务 owner；是否应纳入同一采集生命周期需契约说明 | **PARTIAL** |

**FULL=0。** 这里的 PARTIAL 不是说代码不存在，而是因为本轮没有 Product/Electron/Windows 执行证据，且 Ground 控制面与 Catalog 控制面的边界没有被验证。

## 4. 生命周期能力核对

### 已有源码证据

- **启动/接纳**：`CollectionScheduler.submit` 具备 bounded queue、active budget、exact job id 和重复 admission 保护；`run_catalog_collection` 绑定 site/device/operation。
- **单源取消**：Catalog 通过 exact ticket/owner 取消 pending work；`CollectionScheduler.cancel`、`cancel_owned`、`cancel_pending` 可见。
- **全局停止**：Catalog `request_shutdown` 汇总 finite owners、runtime owners 和 terminal；child server 以 `probe_owned_shutdown` 循环至 closed 后再写关闭证明。
- **排空**：`DRAIN_UNCONFIRMED` 与 parked/active/pending 状态被区分；`v2_persistent_catalog.py:3829-3942` 将未确认排空保持为 pending/unconfirmed，而不是成功。
- **Raw-first**：`CollectionEngine.execute` 先持久化 receipt/Raw，再尝试 parse/project；解析失败不应抹掉 Raw 的代码路径存在。
- **代次/恢复**：resident plan journal 使用 plan/generation/launch/cycle 组合身份，并对 `START_PENDING`、`ACTIVE`、`STOP_REQUESTED`、`REVOKED` 做状态约束。
- **Syslog 释放门槛**：`ProductRuntimeSyslog.shutdown_resources_released` 与 `integer_syslog_desktop.py` 区分资源确实释放和仅完成 Raw seal。

### 未被本轮执行验证的能力

- Electron 正式宿主启动后，Catalog 与 Ground 是否会同时持有同一设备/来源。
- Ground `GroundTaskScheduler`/`DeepMrCollectionScheduler` 是否会实际发起与 Catalog 相同的生产采集。
- Syslog TCP/UDP listener 在 Windows 停止、宿主异常退出、重启后是否真实释放并可重新绑定。
- 多源并发中单源停止是否不影响其他 source。
- Writer、socket、SSH/Telnet、文件句柄和后台线程是否全部释放。
- 冷启动恢复是否只恢复新代次且不重复派发。

## 5. 直接旁路与静态导入检查

当前 `CollectionEngine()` 的直接实例化出现在 Ground wiring、Heartbeat、Quick Ping、AC/MESH、Online MR、离线 replay、H3C replay、Electron test fixture 及测试目录。它们不能统一等同为生产旁路：

- **可解释为业务执行器/离线回放**：`quick_ping_v2.py`、`heartbeat_v2.py`、`v2_syslog_history_replay.py`、`v2_h3c_optical_replay.py`。
- **需要进一步隔离证明**：`ground_unattended` 相关 wiring、`electron_loopback_syslog.py`、`v2_ground_wiring.py`。
- **测试/fixture**：`apps/desktop_electron/tests/fixtures/terminal-replay-writer.py` 及 `tests/**`。

本轮没有发现一个可以仅凭静态搜索就确认“所有正式业务都绕过 Core Scheduler”的证据；但 Ground 正式 Product 入口与两个 scheduler 的并存，足以形成 P1 结构风险。

## 6. ROG 可直接执行的任务切片

1. **P1：定义 Ground 与 Catalog 的唯一生产采集边界。** 对每一个 Ground API action 标注：仅编排、进入 Catalog scheduler，还是允许独立 resident listener。禁止同一 source 同时由两套 owner 产生任务。
2. **P1：增加 Product smoke 证据。** 在隔离数据目录启动正式 Electron Backend，分别触发 AC/FIT-AP、switch/LLDP、Syslog TCP/UDP、Quick Ping、Heartbeat、Online MR/MESH，记录 Task/Session/Generation/Raw receipt/Current/History。
3. **P1：补 Syslog listener 生命周期证据。** Windows 下记录 TCP/UDP bind、stop、drain、socket close、rebind 以及宿主异常退出后的重启结果。
4. **P1：补跨 owner 资源隔离证据。** 证明单源停止不会误停其他 owner，也证明全局 stop 不会留下后台线程/句柄。
5. **P2：为 direct `CollectionEngine` consumer 建立登记表。** 每个实例必须标注 Product owner、是否由 Core Scheduler admission 触发、是否只用于 offline replay/test。

## 7. 结论

统一 Catalog 采集链已具备较完整的源码骨架，但截至 `9d2b351...` 不能宣称十类业务已 FULL 接管。最需要总控先裁决的不是重复开发 Core Scheduler，而是 **Ground Supervisor 的正式产品地位及其与 Catalog 统一生命周期的关系**。在该边界完成并有 Electron/Windows 执行证据前，W325 维持 **PARTIAL**。
