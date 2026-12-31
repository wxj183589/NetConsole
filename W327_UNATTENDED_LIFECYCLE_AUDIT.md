# W327｜无人值守生命周期验收审计

状态：**PARTIAL**（源码与测试资产较完整；本轮未能执行 pytest、Electron、Windows 或现场测试）

## 1. 基线与既有成果状态

- 当前远端 `nc-v2`：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 本轮未将旧分支或未合入分支当作主线证据。
- 旧成果集成状态按 `PUSHED`、`MERGED/patch-equivalent`、`INTEGRATED`、`VERIFIED` 分开记录：

| 成果 | 当前主线状态 | 证据/说明 |
|---|---|---|
| A187 三源显式停止冷恢复 | **MERGED/patch-equivalent** | 当前 HEAD `9d2b351` 含 staged three-source explicit stop recovery；未因本轮重新执行而升级为 VERIFIED |
| A188 离线 MESH 精确停止 | **PUSHED / NOT INTEGRATED** | 目标远端分支存在，当前主线未找到该成果的主线提交关系；不得按分支存在视为集成 |
| A189 Product close failure | **PUSHED / NOT INTEGRATED** | `tests/test_v2_product_close_failure.py` 不在当前主线；关闭失败证据缺口仍在 |
| B214 FIT-AP 跨设备同 IP 隔离 | **PUSHED / NOT INTEGRATED** | 当前远端分支存在，未确认进入 `nc-v2` |
| C192 AC 历史身份切换 | **PUSHED / NOT INTEGRATED** | 当前远端分支存在，未确认进入 `nc-v2` |
| C193 FIT-AP 当前详情身份 | **PUSHED / NOT INTEGRATED** | 当前远端分支存在，未确认进入 `nc-v2` |
| D194 轨旁 LLDP 地址代次 | **PUSHED / NOT INTEGRATED** | 当前远端分支存在，未确认进入 `nc-v2` |
| E211 跨换装查询 | **PUSHED / NOT INTEGRATED** | 当前远端分支存在，未确认进入 `nc-v2` |
| F199 恢复证据 | **MERGED/patch-equivalent** | 分支与主线为 patch-equivalent；本轮没有重新执行其运行测试 |
| F200 H3C Parser/旧 Facts 兼容 | **PUSHED / NOT INTEGRATED** | 当前主线未达到该分支的完整集成状态；真实 9,693 条报文复测不在本轮证据中 |

“PUSHED”表示远端有分支/提交；“MERGED/patch-equivalent”表示主线已有等价变更；两者都不等于本轮 `VERIFIED`。

## 2. 生命周期源码证据

### 单源停止

`src/netconsole/backend/v2_persistent_catalog.py:1265-1317` 收集 finite/runtime owner 的 `request_shutdown`；`v2_persistent_collection_admission.py` 对 exact job ticket 做 cancel/join。Resident plan journal 在 `src/netconsole/backend/v2_product_runtime_resident_plan.py:341-385` 区分 `STOP_REQUESTED` 与 `REVOKED`，且要求匹配 plan/generation/launch/cycle。

**判断：CODE VERIFIED；PRODUCT/Windows NOT VERIFIED。**

### 全局停止与排空

`v2_persistent_catalog.py:3829-3942` 以 owner drain、scheduler active/pending 和 `DRAIN_UNCONFIRMED` 决定是否 pending；`v2_persistent_catalog_child.py:2285-2322,2364-2384` 在 Backend lifespan 结束前循环 `probe_owned_shutdown`，并在关闭完成后再写 native launch close proof。

**判断：CODE VERIFIED；实际超时、强退和跨源影响 PARTIAL。**

### Writer/Socket 关闭

`src/netconsole/backend/v2_product_runtime_syslog.py:130,400-443` 和 `src/netconsole/application/rail_transit/v2_integer_syslog_desktop.py` 将 `shutdown_resources_released` 与 Raw seal 分开；Ground `SyslogUdpReceiver`、`IntegerSyslogIngress`、`ProductRuntimeSyslog` 仍是不同实现集合。

**判断：CODE VERIFIED（状态门槛）；socket/句柄实际释放 NOT VERIFIED。**

### 异常恢复/冷启动

Resident plan journal 有 `RECOVERY_CLAIM` 和新 launch/cycle 约束；当前主线存在 `tests/test_v2_native_three_source_pause.py`、`tests/test_v2_product_runtime_syslog.py` 等测试资产，覆盖 writer exit、pause/explicit-stop、saved plan resume、mixed recovery 等场景。

**判断：CODE/TEST ASSET VERIFIED；本轮执行 BLOCKED。**

## 3. W327 场景矩阵

| 场景 | 源码证据 | 当前测试资产 | 本轮执行结论 | 状态 |
|---|---|---|---|---|
| 单源停止 | exact owner shutdown、exact ticket cancel | `test_v2_product_cross_source_managed_drain.py` 多个 exact stop 测试 | pytest 不可用，未执行 | **PARTIAL** |
| 全局停止 | `request_shutdown` 汇总 finite/runtime owners | `test_v2_product_runtime_syslog.py` 有 mixed/ground stop 场景 | 未执行 | **PARTIAL** |
| `DRAIN_UNCONFIRMED` | Catalog probe 保留 pending/unconfirmed | 有 drain/pause 相关测试资产 | 未执行 | **PARTIAL** |
| Electron 宿主退出 | `_DesktopUvicornServer` drain + child probe | `apps/desktop_electron/tests/shutdown-failure-process.test.ts` 存在 | Linux 不能代替 Electron/Windows | **NOT VERIFIED** |
| Writer 关闭 | runtime release gate、writer close proof | `test_v2_native_three_source_pause.py`、syslog runtime tests | 未执行 | **PARTIAL** |
| TCP/UDP 资源释放 | Product/Ground 两套 listener 代码 | `test_v2_product_cross_source_managed_drain.py` 及 syslog tests | 无真实 socket 运行证据 | **NOT VERIFIED** |
| 采集器异常退出 | recovery journal、owner state | `test_v2_product_runtime_syslog.py` 有 process/thread failure 场景 | 未执行 | **PARTIAL** |
| 冷启动恢复 | `RECOVERY_CLAIM`、新 launch/cycle | `test_v2_native_three_source_pause.py`、`test_v2_product_runtime_syslog.py` | 未执行 | **PARTIAL** |
| 防重复派发 | exact identity、journal transitions、scheduler dedupe | scheduler/unit/product tests 存在 | 未执行；无 Product/Electron 证据 | **PARTIAL** |
| Raw 保留/Current 保护 | Raw-first engine、failure status/Current gate 代码 | `tests/test_v2_collection_engine.py`、catalog recovery tests | 未执行，未核对四库实数据 | **PARTIAL** |

## 4. 关键缺口

### P1：正式 Product 的两个生命周期控制面

Electron 正式 API 挂载 Ground route，桌面模式构造 `GroundUnattendedSupervisor`。该 supervisor 建立 `GroundTaskScheduler` 与 `DeepMrCollectionScheduler`，同时 Catalog 建立 `CollectionScheduler`。必须明确哪些业务归 Core Scheduler，哪些只是 Ground 编排/长驻 listener；目前源码没有一份可验证的唯一 ownership contract。

### P1：A189 关闭失败成果未进入主线

当前主线没有 `tests/test_v2_product_close_failure.py`，因此“关闭失败时不误报关闭、保留证据、阻止重新开放”的专门 Product 证据未能确认已集成。

### P1：Syslog 双协议实际释放

当前同时存在 ProductRuntimeSyslog、Ground SyslogUdpReceiver、IntegerSyslogIngress 等资源路径。应在 Windows 正式宿主中记录 TCP/UDP fd/socket、listener thread、writer process、rebind 结果；Linux/源码不能替代。

### P1：恢复与 FIT-AP identity 绑定

当前 FIT-AP 主线仍使用 `devices.device_id` 作为 `fit_ap_id`，因此恢复、Task、Raw receipt 和 History 可能继续依赖混合身份。W326 的独立实体决策必须先冻结，不能把已有恢复测试直接扩大为独立 FIT-AP 模型已完成。

## 5. ROG 执行建议

1. 先给 Ground/Scheduler/Catalog 划出唯一 owner 边界，并在 Product smoke 中证明同一 source 只被一个生命周期控制面接纳。
2. 以隔离 dev-v2 数据目录执行 W298–W300 与当前恢复测试；每个测试记录 `Tasks/Session/Generation/Raw receipt/Current/History`，不要只看 HTTP 结果。
3. 将 A189 close-failure patch 集成或明确替代提交，再重新执行关闭失败、强退、排空超时三类测试。
4. 在 Windows Electron 下做 TCP/UDP listener stop/restart、writer exit、宿主异常退出、冷启动恢复和资源释放证据采集。
5. 在 FIT-AP 独立 Schema 决策前，不宣称当前恢复链已经覆盖独立 FIT-AP 身份。

## 6. 结论

W327 的源码状态是 **PARTIAL**：启动、停止、排空、恢复和 Raw-first 规则已有较多实现；但本轮没有可执行 pytest 环境，也没有 Windows/Electron/现场证据。`STOP_REQUESTED`、`DRAIN_UNCONFIRMED` 与 `shutdown_resources_released` 的区分是正确方向，不能用它们的静态存在替代真实执行。
