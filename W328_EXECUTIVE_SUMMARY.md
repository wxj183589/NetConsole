# W328｜最新主线增量独立审计摘要

## 1. 审计基线与结论状态

| 项目 | 状态 | 结论 |
|---|---|---|
| W328-01 统一采集引擎增量 | **PARTIAL** | 当前远端主线的核心 Collection/Scheduler/Ground 控制代码与 W325 基线没有实质差异；Electron 仍可构造 Catalog 控制面和 Ground 独立控制面。 |
| W328-02 FIT-AP 身份架构 | **FAIL** | 当前 `nc-v2` 仍是 `devices.kind='fit_ap'` 混合模型；没有 `resource_identities`、`fit_ap_devices` 或独立 FIT-AP 主表的生产实现。 |
| W328-03 B215/B216 合同 | **BLOCKED** | B215/B216 在候选提交中仍标为 PROPOSED；只有设计文档，没有对应生产表、签发头、写者 claim、epoch fencing 或 Windows 故障注入证据。 |
| W328-04 W327 生命周期回归 | **BLOCKED** | 当前环境缺少 pytest，且没有 Electron/Windows 实机证据；候选 `3ace` 中的 A189 测试也尚未进入远端 `nc-v2`。 |
| W328-05 架构裁决 | **PARTIAL** | 可以给出唯一实施方向，但不能冻结合同、不能允许 FIT-AP Schema 实施进入生产，直到 B215/B216 的实施门禁和测试证据完成。 |

## 2. 实际 Git 基线

- 仓库：`wxj183589/NetConsole`
- 远端正式分支：`origin/nc-v2`
- 本次读取的实际远端 HEAD：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 用户指定审计 SHA：`3ace2693f1a05231feac9c35976a32c3235f1d89`
- 两者关系：`9d2...` 是 `3ace...` 的祖先；`3ace...` 不在当前 `origin/nc-v2` 指针上。
- 审计分支：`cw/w328-mainline-delta-audit`，从实际远端 `origin/nc-v2` 创建。

因此本报告同时记录：

1. `9d2...` 当前正式主线事实；
2. `3ace...` 指定候选提交包含的增量，但不把候选内容写成已集成主线。

## 3. 最终架构裁决

### 3.1 统一采集引擎

**PARTIAL。** Catalog 侧已有 `CollectionScheduler -> run_catalog_collection -> CollectionEngine` 链路，但正式 Electron Backend 仍挂载 `/api/rail-transit/ground-unattended`，并构造：

- `GroundTaskScheduler`
- `DeepMrCollectionScheduler`
- `HeartbeatSupervisor`
- `SyslogUdpReceiver`

证据：

- `src/netconsole/backend/api/router.py:36,142`
- `src/netconsole/backend/api/main.py:768-839,854-882,1890`
- `src/netconsole/services/ground_unattended/supervisor.py:109-177`
- `src/netconsole/core/v2_collection_scheduler.py:61`

现阶段不能证明两个控制面一定重复派发，但也没有唯一 ownership contract 和 Product/Electron 运行证据。因此不能判定已经形成唯一生命周期权威。

### 3.2 FIT-AP 身份方案唯一推荐

采用 **B215/B216 的方向**，具体为：

```text
唯一整数签发权威：resource_identities(resource_id, resource_class)
普通设备实体：devices
FIT-AP 实体：fit_ap_devices
AC：devices 中 kind=ac 的普通设备
```

`resource_identities` 只能负责统一签发和不可变类别；不得成为普通设备或 AP 业务属性镜像。`devices` 与 `fit_ap_devices` 物理分表，但共享同一受信整数签发空间。原 W326 的 `managed_devices + fit_aps` 仍保留“实体分表”原则，但其中 AP 独立自增序列被 B215 的共享签发约束取代。

Dot D20 的 `entity_registry` 不应作为第三个身份所有者；如保留，只能做 typed reference/index，不能签发 ID、复制实体属性或参与模糊合并。

### 3.3 B215/B216 是否可以冻结

**BLOCKED。** 文档本身已明确为 `PROPOSED`，且还存在：

- CONTROL 独立最新签发头和 anchor 的精确字段/字节格式未冻结；
- `resource_identities`、`fit_ap_devices` 尚无生产 DDL；
- Writer claim、epoch fencing、同根接管、跨根 REBIND 尚无生产写入口；
- B216 明确承认“整体 CONTROL 与 anchor 回滚但没有外部信号”超出本地自动防护边界；
- 没有 Windows 原生强退/掉电边界测试、Product 真实运行测试或四库恢复对账。

### 3.4 是否允许 FIT-AP Schema 实施

**BLOCKED。** 在 B215/B216 合同冻结、唯一签发权威实现、普通设备与 FIT-AP API 边界实现、四库 typed reference 迁移和 Windows 故障注入通过前，不应开始正式 Schema 重建或让旧 `devices.kind='fit_ap'` 继续扩展。

## 4. P0/P1 风险

### P0 实施门禁风险（尚未证明已造成数据损坏）

1. **身份签发未落地**：若在没有唯一 CONTROL authority 和 writer fencing 的情况下重建 FIT-AP Schema，可能出现重复签发、错类实体、跨根双写和不可恢复的历史身份污染。
2. **旧 writer fencing 未覆盖新身份合同**：现有 Catalog 的文件身份/进程退出证明是可复用原语，不等于 B216 的全局 CONTROL、epoch、claim 和跨库写 gate 已存在。

### P1

1. Ground 与 Catalog 两个采集控制面并存，唯一 owner 未裁决。
2. B216 的整体 CONTROL 回滚边界没有外部信号时不可自动检测；若产品要求自动防回滚，需要外部单调信号或明确运营恢复流程。
3. A189 Product close-failure 专项测试不在当前 `nc-v2`。
4. 当前 FIT-AP 普通设备 API 仍可接受 `kind='fit_ap'`，数据库边界未强制。
5. Syslog TCP/UDP 的 Windows 真实释放、重绑定和宿主异常恢复未验证。

## 5. ROG 必须先处理的事项

1. 签收唯一 FIT-AP 实体/签发方案：`resource_identities + devices + fit_ap_devices`。
2. 定义 Ground API action 到 Catalog Scheduler 或 resident listener 的唯一 ownership mapping，禁止同一 source 被两套生命周期接纳。
3. 将 B215/B216 从 PROPOSED 拆为可实现字段、DDL、原生 Windows guard、writer claim、epoch/REBIND 和四库 recovery slice。
4. 在生产入口中拒绝普通设备 API 创建/修改/删除/退役 FIT-AP。
5. 集成或明确替代 A189 close-failure 测试。
6. 在隔离 dev-v2 根执行 Product、Electron、Windows 的签发、强退、恢复、双根和资源释放验收。

## 6. CW 可继续独立审计的范围

- ROG 合入 B215/B216 实现后的字段、调用链和测试证据复核；
- Windows 证据包的独立一致性审查；
- FIT-AP 四库 typed reference 消费者审计；
- Ground/Catalog ownership contract 的 Product smoke 证据审查。

## 7. 交付边界

本轮没有修改生产代码、测试代码、Schema、数据库、数据根、V1 或其他 worktree。所有结论区分了“代码存在”“正式入口可达”“合同设计存在”和“实际运行已验证”。
