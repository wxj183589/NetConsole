# W334｜统一采集引擎增量审查

## 基线与审查范围

- 当前 `nc-v2`：`d6042340c5e1164765ee2ff3b2db423ce50831e4`
- W331 参考基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 范围：仅核对本段主线新增的调度、停止、排空、恢复、Syslog 和 Deep-MR 变化，不重做旧专项的完整调用链。

## 实际控制面

### Product Catalog 有限采集

`src/netconsole/backend/v2_persistent_catalog.py:721-738` 在一个 `open_v2_persistent_catalog` capability 中构造 `CollectionScheduler`；AC resource、FIT-AP optical、Switch LLDP/ports、MR mesh/radio、Heartbeat、Quick Ping 等路由在 `:1348-1376` 接收同一 `collection_scheduler`。

这部分的增量判断为 **CODE VERIFIED / PRODUCT NOT VERIFIED**：源码显示有限 Product 路由共享 scheduler，但本轮没有执行 Product HTTP 或 Electron。

### Ground Unattended

正式 Ground runtime 仍在 `src/netconsole/services/ground_unattended/supervisor.py:149-168` 创建：

- `HeartbeatSupervisor`；
- `GroundTaskScheduler()`；
- `DeepMrCollectionScheduler(...)`。

`src/netconsole/services/ground_unattended/application_service.py:3657` 仍直接调用 `DeepMrCollectionScheduler.ordered_candidates`。这不是“类名残留”，而是运行对象在正式 `build_ground_runtime` 路径中被构造和使用。因此最新主线仍有两个实际生命周期控制面，状态为 **PARTIAL**，不是 FULL。

## 本段主线的有效修复

主线新增的停止/恢复修复包括：

- `244058c2c`：Quick Ping 读取线程确认退出前不提前释放；
- `c99aa893a`、`8ba6ec62c`、`8121ec7a6`、`05ede23d9`、`bf894232e`：Syslog listener 启动回滚、线程代次和关闭确认；
- `c714b4366`：交换机精确停止不误报 drain；
- `7f1aa977c`：Heartbeat 冷恢复繁忙结果保留；
- `546bd52ce`、`ffec3443f`、`00d4538c6`：光衰/全站/显式停止意图与退出门禁；
- `d6042340c`：AC 批次恢复保留已观测结果，避免无证据重复派发。

这些提交降低了重复派发、早释放和错误成功风险，但本轮没有执行对应 Python 测试，不能将它们标成运行验收通过。

## Syslog TCP/UDP 长驻资源

当前正式 Product 路径是：

`/api/v2/integer/syslog/*` → `ProductRuntimeSyslog`（`src/netconsole/backend/v2_product_runtime_syslog.py:36-57`）→ `IntegerSyslogDesktopRuntime`（`src/netconsole/application/rail_transit/v2_integer_syslog_desktop.py:346-348`）→ `IntegerSyslogIngress`/listener。

`v2_persistent_catalog.py:1962-1984` 在 `runtime_admission` 下按站点惰性创建 `ProductRuntimeSyslog`；`2110-2129` 的 stop 只有在 `application.stop() is True` 时返回成功。该路径具备代码级单一 Syslog owner 和 TCP/UDP listener drain 判断，但仍缺：

1. Windows 原生端口占用、强退、重启冷读证据；
2. 多来源同时运行的 Product 级资源隔离证据；
3. Syslog listener 与 Ground 的旧 `SyslogUdpReceiver` 是否在同一产品运行模式下互斥的实机证据。

状态：**PARTIAL / WINDOWS NOT VERIFIED**。

## “代码存在但未装配”的增量

以下文件明确拒绝被当作 Product 接管：

| 文件 | 证据 | 状态 |
|---|---|---|
| `src/netconsole/backend/v2_product_deep_mr_contract.py:1-5` | `not installed by the Product runtime` | **NOT INTEGRATED** |
| `src/netconsole/backend/v2_product_deep_mr_owner.py:1-7` | `No actual product native backend is wired here` | **NOT INTEGRATED** |
| `src/netconsole/application/rail_transit/v2_native_syslog_link_delivery.py:1-6` | `not wired into Product` | **NOT INTEGRATED** |
| `src/netconsole/backend/v2_native_syslog_reporter_scope.py:1-6` | `not installed by Product` | **NOT INTEGRATED** |

对应测试存在，例如 `tests/test_v2_product_deep_mr_owner.py`、`tests/test_v2_native_syslog_link_delivery.py`，但测试的是纯 owner/projection contract，不是正式 Product 入口、四库持久化或 Electron 生命周期。

## 生命周期状态矩阵

| 能力 | 代码证据 | 测试文件 | Product/Windows证据 | 状态 |
|---|---|---|---|---|
| Product 有限任务共享 scheduler | `v2_persistent_catalog.py:728`, `1348-1376` | 多个 `test_v2_product_*` | 未执行 | **PARTIAL** |
| Ground 任务/Deep MR | `supervisor.py:155-168` | `test_ground_unattended_scheduler.py` | 未执行 | **PARTIAL / 双控制面** |
| Syslog TCP/UDP stop/drain | `v2_product_runtime_syslog.py`, `integer_syslog_desktop.py` | `test_v2_integer_syslog_ingress.py`, `test_v2_integer_syslog_receipt_integration.py` | 未执行 | **PARTIAL** |
| Quick Ping/Heartbeat stop | Product runtime routes and owner code | `test_v2_product_runtime_heartbeat.py`, Quick Ping tests | 未执行 | **NOT VERIFIED** |
| Deep MR native owner | contract/owner only | owner/projection unit tests | 未装配 | **NOT INTEGRATED** |
| Native Syslog link projection | projection/window/delivery only | link tests | 未装配 | **NOT INTEGRATED** |

## ROG 需要处理

1. 明确 `GroundTaskScheduler`/`DeepMrCollectionScheduler` 是过渡控制面还是正式保留边界；若 V2 要求唯一生命周期控制面，必须给出迁移或隔离提交。
2. 把“未装配” native prototype 与正式 Product 接线分成独立提交，并补充 Product 入口、Raw/Facts/Current/History 和停止证据。
3. 先在 Windows 实机复核 Syslog TCP/UDP 端口释放和 Electron 异常退出，再把当前单元测试结果提升为验收结论。
