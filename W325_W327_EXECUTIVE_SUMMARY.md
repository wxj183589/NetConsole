# W325–W327｜独立审计执行摘要

## 1. 审计结论

| 专项 | 结论 | 一句话判断 |
|---|---|---|
| W325 统一采集引擎 | **PARTIAL** | Catalog 统一链路源码存在，但正式 Electron 仍构造 Ground 独立调度/生命周期控制面；十类业务没有 Product/Electron/Windows 执行证据，不能判 FULL。 |
| W326 FIT-AP 独立模型 | **PARTIAL** | 当前主线仍是 `devices.kind='fit_ap'` + `fit_ap_*` 附表，不满足“FIT-AP 独立实体表”要求；推荐 `managed_devices` + `fit_aps`，`entity_registry` 只作 typed reference index。 |
| W327 无人值守生命周期 | **PARTIAL** | 停止、排空、恢复、Raw-first、release gate 的源码和测试资产存在；pytest 缺失，Electron/Windows/现场未执行，A189 close-failure 专项测试未确认入主线。 |

## 2. 当前主线与用户给定 SHA 的差异

本次读取 GitHub 后，`origin/nc-v2` 实际为：

`9d2b3510358de1e63dd688dca97a763170a42bbb`

用户给出的 `cc3063967381ad9603ef76c0c6391deb5fa0f115` 未出现在本次远端 `nc-v2` HEAD，故本报告所有结论均绑定 `9d2b351...`，没有沿用用户 SHA 作为事实基线。

## 3. 最重要的 P1/P0 事项

### P1-1：Ground 并行生命周期边界

正式 API/Renderer 可达 Ground Unattended；桌面 Backend 构造 `GroundUnattendedSupervisor`，其中有：

- `GroundTaskScheduler`
- `DeepMrCollectionScheduler`
- `HeartbeatSupervisor`
- `SyslogUdpReceiver`

Catalog 另有 `CollectionScheduler`、finite/runtime owners 和 `ProductRuntimeSyslog`。现阶段不能证明两者是否对同一来源重复派发，但它们确实是两个可运行的控制面。ROG 必须先给出唯一 ownership contract，并用 Product smoke 验证。

### P1-2：FIT-AP 实体边界未落地

`devices.kind` 仍包含 `fit_ap`，`fit_ap_ac.fit_ap_id` 仍 FK 到 `devices.device_id`，普通 `register_device/save_device` 仍接受 FIT-AP kind。普通设备 API 与 AC wireless API 的数据库边界尚未由 Schema 强制。

### P1-3：真实生命周期证据缺口

源码区分了 `STOP_REQUESTED`、`DRAIN_UNCONFIRMED`、`shutdown_resources_released`，但没有本轮 Product/Electron/Windows 执行结果来证明 TCP/UDP socket、writer、SSH/Telnet、文件句柄和后台线程释放。

### P1-4：A189 关闭失败证据未确认集成

当前主线没有 `tests/test_v2_product_close_failure.py`，不能将该专项分支状态写成已集成或已验证。

## 4. 十类业务总体判断

- Catalog 可见的 AC、FIT-AP、switch/LLDP、trackside、部分 MR/MESH 具备共享 scheduler 接入骨架，但都只能判 **PARTIAL**。
- Ground 侧在线 MR/MESH、Syslog、Quick Ping、Heartbeat 需标记 **PARTIAL / BYPASS 候选**，直到证明其任务由唯一 Core owner 接纳。
- Offline MESH 是离线 replay 能力，不等于统一在线采集接管，判 **PARTIAL**。
- 当前十类业务 `FULL=0`，不是因为没有实现，而是缺少执行层证据和唯一生命周期边界。

## 5. 测试/环境状态

- `python -m pytest --version`：**BLOCKED**，当前 worktree 无 pytest，且没有 `.venv`/`venv`；本轮没有安装全局依赖、创建新 venv 或修改依赖声明。
- `python -m scripts.check_workspace_layout`：**PASS**，输出 `WORKSPACE_LAYOUT_CHECK=PASS`。
- 现有测试文件/函数只作为 **TEST ASSET** 记录，没有被本轮执行，不升级为 PASS。
- Linux 静态/单元环境不能代替 Windows Electron、Windows native process/socket/handle 及真实设备验收。

## 6. 建议的下一步顺序

1. ROG 冻结 Ground 与 Catalog 唯一 owner/lifecycle 契约。
2. ROG 在隔离 dev-v2 目录执行 Product smoke，覆盖十类业务最小闭环。
3. 优先集成/复核 A189 close-failure 证据。
4. 以 W326 推荐的 `managed_devices`/`fit_aps` 方案冻结 FIT-AP typed identity，再拆分生产 Schema/API/Renderer 任务。
5. Windows Electron 执行停止、排空、强退、恢复、双协议 rebind 和资源释放验收。

## 7. 交付边界

本轮只增加审计文档，没有修改生产代码、测试代码、Schema、数据库、Raw、日志、V1 或其他工作树。结论分为源码证据、测试资产和未验证执行证据，未将 PUSHED 分支冒充 INTEGRATED/VERIFIED。
