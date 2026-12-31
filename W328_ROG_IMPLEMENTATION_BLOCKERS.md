# W328｜ROG 实施阻塞与执行清单

## 1. P0 实施阻塞

### P0-1：身份签发权威缺失

证据：

- 当前 `src/netconsole/repositories/v2_integer_foundation.py:1375-1410` 仍把 `fit_ap` 放在 `devices.kind`；
- `fit_ap_ac.fit_ap_id` FK 到 `devices.device_id`；
- `register_device/save_device` 在 `2527-2573` 仍接受 `fit_ap`；
- `resource_identities`、`fit_ap_devices`、CONTROL HEAD/anchor 在当前远端主线不存在；
- B215/B216 只在候选 `3ace...` 文档中，并明确 PROPOSED。

影响：在没有唯一整数签发、类别不可变、Static witness 和 writer fence 前进入新 Schema，可能造成重复 ID、错类实体、跨根双写和历史引用污染。

ROG 动作：先冻结并实现 B215 方向：`resource_identities + devices + fit_ap_devices`；禁止 `devices.kind='fit_ap'`；再迁移 API/Repository/Task/Raw/Facts/Current/History typed reference。

状态：**BLOCKED**。

### P0-2：整体 CONTROL 回滚边界未形成产品安全策略

证据：B216 第 1 节明确整体 CONTROL 和独立 anchor 同时回滚、且没有外部信号时，无法由本地文件链自动区分旧时刻；当前源码没有外部单调见证或 B216 recovery gate。

影响：如果产品要求无外部信号自动防回滚，当前合同不满足；如果接受限制，必须有明确只读隔离、告警、操作者报告/可信外部证据触发和重新授权流程。

ROG 动作：在合同签收时明确选择“接受外部触发边界”或增加外部单调信号；不得以 `max(id)`、SQLite sequence 或复制 CONTROL 文件代替。

状态：**BLOCKED**。

## 2. P1 生产阻塞

### P1-1：统一生命周期并非唯一控制面

证据：

- `src/netconsole/backend/api/router.py:142` 正式挂载 Ground route；
- `src/netconsole/backend/api/main.py:802` 构造 `GroundUnattendedSupervisor`；
- `supervisor.py:155-157` 构造 `GroundTaskScheduler` 与 `DeepMrCollectionScheduler`；
- Catalog 另有 `CollectionScheduler`。

ROG 动作：建立 Ground action→owner/lifecycle 表，证明同一 source 不会被 Catalog 和 Ground 两套 control plane 同时接纳；将纯编排、resident listener 和有限采集分别标注。

状态：**PARTIAL**。

### P1-2：B215/B216 没有生产实现和故障注入

ROG 动作：实现字段/DDL/索引、S0–S5/SA 持久顺序、claim/epoch/REBIND、旧 writer fencing、Static witness、四库恢复；先做 isolated TEST/VLAB，再 Product/Electron/Windows。

状态：**BLOCKED**。

### P1-3：A189 close-failure 未进入当前主线

证据：`tests/test_v2_product_close_failure.py` 在 `3ace...` 存在，在当前 `9d2...` 不存在；候选测试有 Windows skip 条件。

ROG 动作：集成 A189 或提供等价测试/实现，并在 Windows Product CONTROL 上执行 archive failure 与 shutdown-unconfirmed。

状态：**BLOCKED**。

### P1-4：Syslog TCP/UDP 资源释放未验证

证据：ProductRuntimeSyslog、Ground SyslogUdpReceiver、IntegerSyslogIngress 并存；当前没有 Windows socket/handle/rebind 记录。

ROG 动作：执行双协议 stop、drain timeout、writer exit、宿主异常退出、冷启动 rebind，保存监听端口、进程、线程、句柄和再次 bind 证据。

状态：**NOT VERIFIED**。

### P1-5：四库 typed reference 未跟随 FIT-AP 合同切换

ROG 动作：明确 `entity_kind/resource_id` 在 Static/Dynamic/Tasks/History/Raw receipt 中的 wire 字段，禁止裸整数推断；建立跨 SQLite 应用级 integrity check。

状态：**BLOCKED**。

## 3. 不应重复开发的内容

- 不重复建设第二个 Scheduler 或第二个 FIT-AP ID 方案；
- 不用 W326 的独立 AP 自增序列覆盖 B215 的共享签发方向；
- 不把 `entity_registry` 作为第三个身份主表；
- 不把已有 Catalog native file identity、Raw-first 或 resident plan 代码宣称为 B215/B216 已实现；
- 不把 3ace 候选测试写成当前 `nc-v2` 已集成测试。

## 4. 允许 CW 继续独立审计的任务

1. B215/B216 实现提交后的字段、DDL、锁顺序和四库引用审查；
2. ROG Windows 故障注入证据的独立复核；
3. Ground/Catalog ownership contract 的 Product smoke 对账；
4. FIT-AP API、Repository、Renderer 对普通设备边界的消费者审计；
5. 只读复核 Raw/Facts/Current/History 是否保留原身份和原 receipt。

## 5. 建议执行顺序

```text
合同裁决
  -> resource_identities / devices / fit_ap_devices 实现
  -> typed reference + Static witness
  -> writer claim / epoch / REBIND
  -> isolated TEST/VLAB
  -> Product/Electron
  -> Windows fault injection
  -> Schema/产品集成放行
```

在箭头前置条件未完成前，不允许进入下一阶段或宣布 FIT-AP 架构冻结。
