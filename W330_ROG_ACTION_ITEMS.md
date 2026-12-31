# W330｜ROG 执行清单

所有条目基于 `9d2b3510358de1e63dd688dca97a763170a42bbb`。本清单不是生产修改，也不把建议写成已实现能力。

## P0

### ROG-330-01｜冻结 FIT-AP fresh Schema 与写入口

- 状态：FAIL / `NOT_STARTED`
- 证据：`src/netconsole/repositories/v2_integer_foundation.py:1375-1398,2527-2574,2739-2756`；`src/netconsole/backend/api/device_batch_import_export_router.py:15-20`。
- 任务：新增 `fit_ap_devices`，移除 `devices.kind='fit_ap'`；普通设备创建/编辑/批量导入/退役拒绝 FIT-AP；AC wireless discovery/refresh 成为唯一写入口。
- 验收：数据库 schema 检查、普通设备 API 负向测试、AC wireless Product 正向测试、重复盘点幂等和 AP 消失/恢复测试。

### ROG-330-02｜冻结四库 typed reference

- 状态：BLOCKED
- 证据：Tasks `collection_admissions` 使用 `device_id`（`v2_persistent_collection_tasks.py:274-279`）；History `device_events` 使用 `device_id`（`v2_integer_foundation.py:1487-1494`）；`fit_ap_resource_facts` 仅含 `ac_id`（`:1241-1253`）。
- 任务：明确 `entity_kind/entity_id` 或分别命名的 `device_id/fit_ap_id`；为 AC executor 与 FIT-AP observer 分别建立引用；保持 task/session/generation/raw receipt/history 对账。
- 验收：同数字不同实体测试、同 AC 多 AP 测试、Raw/Facts/Current/History 冷读一致性和错绑拒绝。

## P1

### ROG-330-03｜建立 Catalog/Ground 唯一 ownership contract

- 状态：PARTIAL
- 证据：Catalog `CollectionScheduler`（`v2_persistent_catalog.py:721-738`）；Ground `GroundTaskScheduler`/`DeepMrCollectionScheduler`（`api/main.py:768-817`、`ground_unattended/supervisor.py:155-168`）。
- 任务：列出每个 source/action 的唯一 owner、scheduler、resource 和 drain/recovery witness；区分 resident listener、finite collection、pure orchestration。
- 验收：同一 source 不重复派发；单源停止不误伤其他源；全局 stop 覆盖全部 owner；状态统一落到可验证的 `DRAINED`/`DRAIN_UNCONFIRMED`。

### ROG-330-04｜Windows Syslog TCP/UDP 资源释放

- 状态：NOT VERIFIED
- 证据：`syslog_runtime.py:1483-1509,1602-1779` 有代码清理；没有本轮 Windows 运行日志。
- 任务：在正式 Electron 下执行双协议启动、指定停止、全局停止、异常退出、writer exit、drain timeout 和冷启动 rebind。
- 验收：保存 PID、线程、TCP/UDP port、socket、file handle、Raw receipt、Facts/History 对账；任何残留都不能 PASS。

### ROG-330-05｜Electron Product smoke 与四库冷读

- 状态：NOT VERIFIED
- 任务：Windows 正式入口启动、Renderer 通信、四库 init/reopen、正常关机、强退恢复、版本/Build ID 绑定。
- 验收：证据区分 CODE、AUTOMATION、PRODUCT、WINDOWS；不把 Linux 或 synthetic test 代替 Windows。

## P2

### ROG-330-06｜恢复当前主线缺失的 close-failure 集成证据

- 状态：NOT VERIFIED
- 证据：当前主线没有 `tests/test_v2_product_close_failure.py`，该文件只在候选历史提交/审计比较中出现。
- 任务：集成等价测试或明确替代，执行 Product/Electron/Windows 关闭失败与 `DRAIN_UNCONFIRMED` 证据。

### ROG-330-07｜测试环境恢复

- 状态：BLOCKED
- 证据：本环境 `pytest` 不可导入；本轮没有修改依赖或重建 venv。
- 任务：在项目规定环境中执行已有测试资产，并记录命令、环境、结果和跳过原因。

## 不应重复开发

- 不新建第二个 Catalog `CollectionScheduler`。
- 不把 `fit_ap_ac` 当作 `fit_ap_devices` 的替代。
- 不以 `entity_registry` 或复杂 CONTROL 设施掩盖当前表/引用边界，除非 ROG 的公共合同明确需要。
- 不重写已有 Raw receipt、Tasks/History terminal consistency 和 Catalog drain probe；应围绕类型引用、ownership contract 和 Windows 证据补缺。
