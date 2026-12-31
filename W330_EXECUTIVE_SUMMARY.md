# W330｜V2 P0 增量独立审计摘要

## 1. 审计结论

| 范围 | 状态 | 当前结论 |
| --- | --- | --- |
| 审计基线 | PASS | `origin/nc-v2`、本地 HEAD 均为 `9d2b3510358de1e63dd688dca97a763170a42bbb`。 |
| 相对 W329 的主线增量 | PASS | `9d2..origin/nc-v2` 无新增提交；本轮没有可归因于新主线提交的变化。 |
| FIT-AP 独立分表 | FAIL | 未发现 `fit_ap_devices`；`devices.kind` 仍允许 `fit_ap`，FIT-AP 主键仍引用 `devices.device_id`。实施状态为 `NOT_STARTED`。 |
| 普通设备/FIT-AP 边界 | FAIL | 普通设备写入口、通用 Catalog 查询、批量导入/归档仍接受 `fit_ap`。 |
| 统一采集生命周期 | PARTIAL | Catalog 有 `CollectionScheduler`，Electron 桌面入口的 Ground 运行时又构造 `GroundTaskScheduler` 与 `DeepMrCollectionScheduler`；没有唯一控制面接管证据。 |
| 四库闭环 | PARTIAL | Tasks/History/RSS receipt 绑定已存在，但跨分表所需的实体类型引用尚未形成；FIT-AP resource facts 还主要以 AC 维度表达。 |
| Syslog TCP/UDP 生命周期 | PARTIAL | 源码有双协议启动、停止、排空和失败状态；Product/Windows 资源释放证据不足。 |
| Windows 产品化 | NOT VERIFIED | 当前工作区没有本轮可核验的 Windows Electron 实测日志、进程/Socket/句柄记录或 GUI 截图。 |

结论仅绑定上述 SHA。W329 审计分支 `178f9914207b1a723ffeea1203a9143502e9f398` 是已推送的审计文档分支，不是 `nc-v2` 的生产集成提交；不能把它的报告或候选实现当作主线代码。

## 2. P0/P1/P2 核心缺口

### P0-1｜FIT-AP 仍是普通设备实体

证据：

- `src/netconsole/repositories/v2_integer_foundation.py:1375-1398`：`devices.kind` 允许 `fit_ap`，`fit_ap_ac.fit_ap_id` 外键指向 `devices.device_id`。
- `src/netconsole/repositories/v2_integer_foundation.py:2527-2574`：`register_device()`/`save_device()` 可创建或编辑 `fit_ap`。
- `src/netconsole/backend/api/device_batch_import_export_router.py:15-20`：批量导入 DTO 允许 `kind=fit_ap`。
- `src/netconsole/backend/v2_persistent_catalog.py:213-245`：通用设备 Catalog 接受 `kind=fit_ap`。

影响：普通设备 CRUD、导入、归档与 FIT-AP 无线业务仍共享实体所有权，无法满足“普通设备就是普通设备，FIT-AP 就是 FIT-AP”的产品边界。

最小修复边界：在 fresh V2 Schema 中移除 `devices.kind='fit_ap'`，新增 `fit_ap_devices`；随后先关闭普通设备写入口，再迁移 AC wireless discovery、Repository、Task target、Current/History 和 Renderer。不得只隐藏 UI。

### P0-2｜分表后跨库引用缺少明确实体类型

当前 `tasks.collection_admissions`、`history.collection_history_index` 和基础 `device_events` 仍使用通用 `device_id` 字段；例如 `src/netconsole/repositories/v2_integer_foundation.py:1487-1493`、`src/netconsole/repositories/v2_persistent_collection_tasks.py:274-279`。当前因为 FIT-AP 仍占用 `devices.device_id`，碰撞被模型掩盖；分表后若不改为带实体类型的引用，可能出现任务、Current、History、Raw receipt 错绑或历史污染。

最小修复边界：冻结 `entity_kind + entity_id` 或分别命名的 `device_id`/`fit_ap_id` 合同，并在四库启动、写入、读回时做应用级一致性校验。不能用裸整数推断实体类型。

### P1-1｜Catalog 与 Ground 存在不同调度/生命周期对象

证据：

- `src/netconsole/backend/v2_persistent_catalog.py:721-738` 创建 Catalog `CollectionScheduler`；多个有限采集路由在 `:1348-1382` 绑定它。
- `src/netconsole/backend/api/main.py:768-817,850-884` 桌面正式 `create_app()` 构造并启动 `GroundUnattendedSupervisor`。
- `src/netconsole/services/ground_unattended/supervisor.py:155-168` 构造 `GroundTaskScheduler` 和 `DeepMrCollectionScheduler`。

影响：共享某些 API 或 Raw 规则不等于统一生命周期；当前没有 Product 级证据证明同一来源不会同时被两套控制面接纳，也没有统一映射所有停止、排空和恢复状态。

最小修复边界：建立唯一的 source/action→owner→scheduler→resource contract 表，并让 Ground 的有限采集、resident listener 和纯编排各自有明确的唯一所有权；保持已有 Catalog owner，不新建第三套 Scheduler。

### P1-2｜Syslog 双协议 Product/Windows 资源释放未验证

`SyslogUdpReceiver.start()` 在 `src/netconsole/services/ground_unattended/syslog_runtime.py:1483-1509` 绑定 UDP，并可创建 TCP `TcpServer`；`stop()` 在 `:1602-1779` 关闭 TCP/UDP、线程、Raw writer、压缩 worker 并报告 `success`/`drain_timed_out`。Catalog 的停止探针在 `src/netconsole/backend/v2_persistent_catalog.py:3844-3979` 区分 `DRAINED`、`FINALIZATION_FAILED`、`UNCONFIRMED`。

这些是 CODE 证据，不是 Windows 实测证据。需要保存双协议端口、线程、进程、文件句柄、正常退出、异常退出、重绑定和冷启动日志。

### P2｜测试/环境证据不足

- `pytest` 当前不可用：`python` 导入结果为 `ModuleNotFoundError: No module named 'pytest'`；本轮未安装全局依赖或重建 venv。
- `tests/test_v2_product_runtime_syslog.py`、`apps/desktop_electron/scripts/integer-runtime-syslog.test.mjs`、`apps/desktop_electron/tests/real-backend.test.ts` 等测试资产存在，但本轮未执行，不能写成 PASS。
- `integer-runtime-syslog.test.mjs:89-90` 在非 Windows 跳过 Windows 运行段；`shutdown-failure-process.test.ts:12` 仅在 Linux/macOS 运行 synthetic drain-failure 段。它们不能代替 Windows Product 验收。

## 3. W330-01 状态词汇

| 事项 | 状态 | 说明 |
| --- | --- | --- |
| `fit_ap_devices` 生产 Schema | `NOT_STARTED` | 当前主线没有该表。 |
| W329 审计成果 | `PUSHED` | 分支 `cw/w329-fit-ap-separation-audit` / `178f991...` 已推送，但未合入主线。 |
| FIT-AP 分表进入 `nc-v2` | `NOT_STARTED` | 当前 `git diff 9d2..origin/nc-v2` 为空。 |
| FIT-AP Product 完整接管 | `NOT VERIFIED` | 当前仍是混合实体模型。 |

## 4. 本轮验证范围与限制

- 只读检查当前 GitHub `nc-v2`、W328/W329 审计文档和当前仓库测试资产。
- 未修改生产代码、Schema、测试、数据库、Raw、V1 或其他 worktree。
- 未执行 pytest、Electron、Windows、真实设备或现场验收。
- 未把测试文件存在、源码路径存在或 synthetic test 定义写成运行通过。

## 5. ROG 下一步优先级

1. 冻结并实现 fresh V2 的 `devices`/`fit_ap_devices` 最小 Schema 与 API 边界。
2. 同批冻结四库 typed reference，先迁移普通设备写入口和 AC wireless 唯一写入口。
3. 建立 Catalog/Ground ownership contract，证明同一 source 不会被两套控制面重复接纳。
4. 在 Windows Product 上执行 Syslog TCP/UDP、异常退出、排空超时和冷启动重绑定证据采集。
5. 只有以上证据具备后，才可把 FIT-AP 分表或统一采集标记为 `INTEGRATED`/`VERIFIED`。
