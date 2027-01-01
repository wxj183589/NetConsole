# W332–W335｜ROG/DSH 待处理事项

## P0

### FIT-AP 分表闭环

**证据**：`src/netconsole/repositories/v2_integer_foundation.py:1375-1398,2527-2574,2739-2756`；当前主线无 `fit_ap_devices`。PR #163/A193/A194、A203 均未集成。

**建议切片**：

1. 以当前 `d6042340c` rebase split Static foundation。
2. `devices` 只允许普通设备/AC；新增 `fit_ap_devices` 与 AC 外键和不可孤立约束。
3. 关闭普通 CRUD、导入、批量退役对 FIT-AP 的写路径。
4. 接入 AC 无线目录、AP 详情和 Radio/WLAN 的 typed backend API。
5. 对 Static/Dynamic/Tasks/History/Raw/Facts 添加同类型、同归属、冷读和负向测试。

**验收**：普通设备列表不返回 FIT-AP；普通设备写 API 拒绝 FIT-AP；AC 无线入口可读 AP/Radio/WLAN；四库重启后身份不串线；Product 入口执行并能回放 Raw/History。

## P1

### 收敛 Ground 生命周期

**证据**：`src/netconsole/services/ground_unattended/supervisor.py:155-168` 仍有 `GroundTaskScheduler` 和 `DeepMrCollectionScheduler`；Product Catalog 另有 `CollectionScheduler`（`src/netconsole/backend/v2_persistent_catalog.py:728`）。

**建议**：明确这两个 Ground scheduler 的正式职责；若统一引擎要求唯一控制面，迁移任务接纳、停止、排空、恢复到 Catalog/CollectionEngine，或以明确受管边界证明它们不是第二个采集控制面。

**验收**：正常/重复/单源/全局停止、DRAIN_UNCONFIRMED、异常退出、冷启动恢复和资源释放都从正式入口执行，并能证明没有双重派发。

### 装配或隔离 native prototypes

**证据**：`v2_product_deep_mr_contract.py:1-5`、`v2_product_deep_mr_owner.py:1-7`、`v2_native_syslog_link_delivery.py:1-6`、`v2_native_syslog_reporter_scope.py:1-6` 明确未安装。

**建议**：不要以 unit test 作为 Product 完成标志。要么提交正式接线、四库写入和停止路径，要么保持 experimental/NOT INTEGRATED 标记并禁止 Product 入口调用。

### Syslog Windows 产品证据

**证据**：`ProductRuntimeSyslog` 已经通过 `IntegerSyslogDesktopRuntime` 管 TCP/UDP listener，stop 路由要求 `stop() is True`；但本轮没有 Windows 实机证据。

**验收**：端口占用、单协议失败、TCP/UDP 并发、指定停止、全局停止、Electron 强退、重启冷读、socket/thread/handle 释放，并核对 Raw receipt 与 History 终态。

## P2/证据治理

1. 对 `git cherry` 为 `-` 的 A187/A188/A189/B214/C192/C193，保留“patch-equivalent / 非原始 SHA”标记，补充主线复测 SHA；不要重复 cherry-pick 原始提交。
2. D194/E211/F200 只选择未进入主线的提交，避免重复已经等价进入的部分。
3. PR #163 仍是 DRAFT；A203/D198 必须在 split foundation 后再接入，先补 Product negative/positive tests。
4. 真实测试环境当前缺少 pytest；不能把本轮源码审查或仓库测试文件计为 PASS。Windows/Electron/GOLDEN/FIELD 仍需独立证据。

## 本轮边界

本轮没有修改任何生产代码、正式 Schema、数据库、V1 或其他工作树；仅在独立审查分支新增本报告文件。
