# W296｜业务验收契约

| 项目 | 值 |
|---|---|
| 仓库 | `wxj183589/NetConsole` |
| 验收基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 基线提交 | `fix: recover staged three-source explicit stops` |
| 分支 | `cw/w296-w297-contracts` |
| 生产代码修改 | 0 |
| 本文状态 | PARTIAL：契约已整理；真实数据、Windows 和现场执行仍未验证 |

## 1. 使用规则

本文件把 W293–W295 的源码风险和证据缺口转换为可执行的验收条件。它不是对尚未确定的现场协议作假设，也不替代 ROG 对公共契约的最终决定。

每个场景只有在以下条件全部满足时才能标记 `VERIFIED`：

1. 使用当前 Product 入口，而不是直接调用内部函数或旧服务。
2. 记录输入样本、site/device/address/task/session/generation 身份。
3. 检查 Tasks、Raw receipt、Facts、Current、History 之间的绑定。
4. 对失败、未知、取消、排空未确认分别断言，不能把它们折算为成功。
5. 记录执行平台、源码 SHA、测试命令、数据摘要和证据路径。

证据层级：

| 层级 | 含义 | 可证明内容 |
|---|---|---|
| CODE | 源码路径和静态调用关系 | 实现意图和保护条件 |
| TEST | 在隔离 fixture 中执行的测试 | 可重复的局部行为 |
| PRODUCT | 从 V2 Product API/子进程进入的测试 | 消费者、四库和证据链的组合行为 |
| WINDOWS | Windows Electron/Backend 实机执行 | 进程、Socket、句柄、DPI/运行时和冷启动行为 |
| FIELD | 真实设备或已核证 Golden 数据 | 现场协议和业务语义兼容性 |

## 2. 时间语义契约（MR/MESH/WMESH）

### 2.1 字段不变式

对每条可解析记录，系统应尽可能同时保留：

- `device_time`：设备或日志正文声明的时间；不得用接收时间覆盖。
- `received_at` / `receive_time`：V2 收到原始字节的时间；不得伪装成设备时间。
- `event_time`：用于该接口排序/筛选的规范时间，必须有明确来源。
- `event_time_source` 或等价质量字段：说明是设备时间、接收时间、采集时间或不可判定。
- `clock_offset_ms`（如果可计算）：保留设备时间与接收时间的偏差。

缺失字段不能通过猜测补齐；Raw 必须在解析失败或时间异常时仍可回放。

### 2.2 场景契约

| ID | 场景 | 前置与入口 | 预期行为 | 失败判定 |
|---|---|---|---|---|
| T-01 | 设备时间晚于接收时间，偏差在产品允许范围内 | 用带设备时间的 MR/MESH/WMESH Raw 从 V2 Product 入口写入；同时记录 `received_at` | 保留两种时间；`event_time` 按已批准策略选择；质量字段明确，不能静默成功/静默校正 | 任意时间被覆盖、偏差消失、来源未标记 |
| T-02 | 设备时间晚于接收时间，偏差超过阈值（至少 5s、30s、60s 三档） | 同上，分别运行三次；WMESH 实时路径应覆盖 `_quality` 的 `CLOCK_OFFSET/CLOCK_JUMP` 分支 | 当前源码预期：Raw 先保留；WMESH 超阈值可将 `event_time` 回退 `receive_time`，但仍保留 `device_time`/offset。Online MR 内部指标的策略必须由 ROG/业务确认后固定 | 未来时间被当作无质量标记的正常排序时间，或回退后丢失设备时间 |
| T-03 | 设备时间早于接收时间 | 设备时钟落后 5s、30s、60s；从同一 Product 入口运行 | 记录负偏差和来源；不把“早于接收”当作数据缺失；排序规则与 T-02 对称且可解释 | 负偏差被截断、记录丢失或错误显示为成功 |
| T-04 | 输入带时区偏移 | 同一瞬间分别用 `+08:00`、`Z` 和已批准设备时区输入 | 规范化后的 epoch/UTC 一致；原始偏移或来源保留；禁止依赖 Linux/Windows 本地时区产生不同结果 | 同一输入在平台时区变化后 epoch、排序或分页变化 |
| T-05 | 时间字段缺失或格式无效 | 缺 `device_time`、缺 `received_at`、格式错误各一例 | 缺设备时间时只能以接收/采集时间作为显式 fallback；缺接收时间时进入未知/不可判定并保留 Raw；解析错误不得生成伪时间 | 缺失时间被默认为成功、使用本地当前时间或丢弃 Raw |
| T-06 | 跨来源时间交错 | analysis、switch history、switch realtime、WMESH/MR 事件时间交错且含相同时间 | 先按统一时间键全局 merge/sort，再分页；保留来源和 tie-break，不能按来源分段 append | 页面出现来源分块、跨页重复/遗漏或 tie-break 不稳定 |
| T-07 | Ground WMESH 查询 | 同一批记录使 `event_time` 顺序与 `receive_time` 顺序相反；分别调用列表、监控、Raw 查询 | 每个接口声明使用 event window 还是 receive window；返回字段同时保留两者；列表、监控和 Raw 的分页语义一致 | 同名历史查询在不同接口隐式使用不同时间；筛选结果不可解释 |
| T-08 | 历史回放分页 | 记录包含相同时间、跨来源时间和边界时间；重复使用同一 cursor | 稳定排序键包含时间、来源和唯一身份；cursor 前进无重复/遗漏，重放相同 cursor 结果一致 | 仅用时间排序、跨页跳过、重复或受插入顺序影响 |

### 2.3 当前代码核对点

- WMESH 实时路径：`src/netconsole/services/local_network_services/wmesh_event_parser.py`、`src/netconsole/services/ground_unattended/syslog_runtime.py`。当前已看到 `CLOCK_OFFSET/CLOCK_JUMP` 和 Raw-first 保护。
- Online MR/MESH：`src/netconsole/services/rail_transit/online_mr_diagnosis_parser.py`、`src/netconsole/services/online_mr/query_service.py`、`src/netconsole/services/online_mr/session_time_alignment.py`。当前仍需产品决定内部指标超阈值设备时间的排序策略。
- Offline MESH：`src/netconsole/parsers/mesh_log_parser.py`。无时区日志的 epoch 转换必须通过跨平台 fixture 验证，不能把本地 `TZ` 行为当作协议事实。
- Ground 查询：`src/netconsole/repositories/ground_unattended_repository.py`、`src/netconsole/services/ground_unattended/monitoring.py`、`src/netconsole/services/ground_unattended/raw_query.py`。列表按 `receive_time`、其他消费者使用 event/device fallback 的差异必须在契约中显式化。

## 3. FIT-AP 身份与地址契约

### 3.1 身份不变式

- 主身份是 `(site_id, device_id)` 整数身份；IP 不是身份。
- `address_id` 是独立的管理地址周期身份，绑定 `device_id + role + address + validity period`。
- MAC、序列号、AC scope、APID 和原始盘点是物理证据；证据不足时必须返回冲突/未知，而不是按 IP 猜测。
- 设备替换生成新 `device_id`，可以继承物理位置/位置名称，但不继承旧设备的 Raw、Facts、Current 或 History。

### 3.2 场景契约

| ID | 场景 | 预期整数身份与地址 | Raw/Facts/Current/History 预期 | 失败判定 |
|---|---|---|---|---|
| F-01 | 同一设备 DHCP 改址 | `device_id` 不变；创建 successor `address_id`，关闭旧地址周期 | 改址前后的 Raw receipt、task/session、Facts/Current/History 各自绑定对应地址周期 | 生成新设备、覆盖旧地址历史或只按 IP 合并 |
| F-02 | 不同设备使用相同 IP | 不得静默合并；旧活动地址冲突时拒绝/进入明确冲突状态 | 两个设备的 Raw 和身份不能互相读取；冲突证据留存 | 第二设备得到旧 `device_id` 或旧 Current 被覆盖 |
| F-03 | MAC 不变、IP 变化 | MAC/序列号等强证据不变时保持 `device_id`，仅地址周期变化 | 历史包含每个 `address_id`；Raw receipt 不变 | IP 变化被当作换机，或旧地址周期被删除 |
| F-04 | 设备换机 | 旧设备显式退役；新设备有新整数 `device_id`；需要不同 MAC/序列号等证据 | 写入 replacement edge；新设备可继承位置元数据；旧/新证据严格隔离 | 仅凭同 IP、同名或同位置自动继承设备身份/历史 |
| F-05 | 旧设备退役 | 旧设备进入 retired，不再被新的 Product 采集选中 | 旧 Raw/Facts/Current/History 可读；退役动作可追溯 | 退役后任务继续写入旧 Current，或历史不可回放 |
| F-06 | 新设备接管物理位置 | 只继承物理位置、位置名称、区间/站点元数据 | 新设备产生自己的 Task/Raw/Facts/Current/History；replacement edge 可追溯 | 位置继承导致旧设备事实复制到新设备 |
| F-07 | 历史地址缺失 | 无法证明 predecessor 时返回 unknown/conflict，要求补证据 | 不创建猜测性的 address period 或 History 关联；原始输入保留 | 用当前 IP 或默认地址补出身份关系 |
| F-08 | 地址复用 | 旧周期先关闭，新设备按物理证据/显式替换登记；同文字 IP 仍有不同 `address_id` | 两个周期和所有 receipt 独立可查；Current 只指向有效设备/地址 | IP 作为主键导致跨设备历史串线 |

### 3.3 当前代码核对点

- 身份/地址：`src/netconsole/core/v2_integer_identity.py`、`src/netconsole/core/v2_identity_mapping.py`、`src/netconsole/repositories/v2_persistent_management_address.py`。
- FIT-AP 发现/换机：`src/netconsole/backend/v2_persistent_fit_ap_discovery.py`、`src/netconsole/repositories/v2_persistent_fit_ap_discovery.py`。
- 四库与 receipt：`src/netconsole/repositories/v2_persistent_fit_ap_resources.py`、`src/netconsole/repositories/v2_persistent_collection_tasks.py`。

## 4. 统一采集生命周期契约

### 4.1 通用不变式

每次执行必须能关联 `site_id/device_id/address_id/task_id/session_id/generation_id`（站点级 Syslog 可明确 device scope 为空）。Owner/Scheduler/CollectionEngine 的公共契约由 ROG 维护；本文件只定义可观察结果。

Raw receipt 先于 Facts/Current/History 的成功发布。解析失败保留 Raw；失败/未知/取消/排空未确认不得覆盖已有有效 Current。停止成功必须以实际 drain/释放证据为准，而不是以收到停止请求为准。

### 4.2 场景契约

| ID | 场景 | 操作 | 预期 Tasks/资源/证据/UI | 失败判定 |
|---|---|---|---|---|
| L-01 | 正常启动 | Product API 启动单源/多源计划 | Owner 通过正式调度接纳；Tasks/Session/Raw receipt 形成；Facts/Current/History 与身份一致；UI 显示 RUNNING/COMPLETED 的真实状态 | 只有 UI 成功但无 task/raw，或任务身份不一致 |
| L-02 | 重复启动 | 用同一计划、代次和 idempotency key 重复提交；再用新代次提交 | 同一意图幂等或明确拒绝；不重复派发；新代次有独立 evidence | 重复 task、重复 Raw 或旧代次被覆盖 |
| L-03 | 单源停止 | 多源运行时停止一个来源 | 仅目标 Owner/任务进入停止/排空；其他来源继续并保持原身份/资源 | 误停其他来源、全局 Current 被清空 |
| L-04 | 全局停止 | 停止所有源 | 记录 STOP_REQUESTED -> drain-confirmed terminal；所有资源可观测释放；成功/失败按源分别记录 | 只记录请求即显示 STOPPED，或漏掉未完成源 |
| L-05 | 排空超时 | 在正在读写的源上阻塞 drain | 返回 DRAIN_UNCONFIRMED/等价未知；保留原始证据与任务状态；不得伪报成功 | 超时被显示为 SUCCESS/STOPPED，或强制删除 Raw |
| L-06 | 采集器异常退出 | 在 receive、parse、finish 或 writer 阶段终止子进程 | 现有 Raw/receipt 保留；任务进入可解释失败/未确认；下次启动按 generation/owner 恢复或阻止重复派发 | 异常退出后无证据、Current 被错误覆盖或重复采集 |
| L-07 | Electron 异常退出 | 终止正式 Electron/Backend 进程，重新用新 launch_id 启动 | 冷启动验证旧 launch、plan journal、task/session/raw/history；只恢复可证明的 owner，不能重复派发已确认任务 | 仅靠内存恢复、旧 launch 被复用或漏恢复 |
| L-08 | 冷启动恢复 | 在 START_PENDING/ACTIVE/STOP_REQUESTED/REVOKED 等边界重启 | 依据 journal/generation/receipt 选择恢复、阻塞或完成 revoke；stage 文件按规则处理 | 未核对 stage/receipt 就恢复，或阻塞场景被当成功 |
| L-09 | 多源并发 | Syslog + Quick Ping + Heartbeat + finite SSH 同时运行 | 各源有独立 Owner/Task/Raw binding；受同一批准的资源边界；停止一源不误伤其他源 | 预算失控、重复 dispatch、跨源 task/raw 绑定 |
| L-10 | 单源失败、其他继续 | 让一个 adapter/源超时或解析失败 | 失败源保留 Raw/错误；其他源完成并发布各自事实；总体状态表达部分失败/部分完成 | 一个失败覆盖全局 Current，或所有源被错误标离线 |
| L-11 | 显式停止/暂停 stage 后 writer kill | 在 `STOP_REQUESTED` 或 staged `REVOKED` 写入之间杀死 writer，再冷启动 | 最新 HEAD 的 `tests/test_v2_native_three_source_pause.py` 预期：stage/journal/evidence 不丢；暂停为 PAUSED，显式停止为 STOPPED；恢复生成新 launch/必要新 cycle，不重复旧 receipt | stage 恢复未经校验、重复派发、缺 Raw/History 仍显示成功 |

### 4.3 当前增量重点

`9d2b3510358de1e63dd688dca97a763170a42bbb` 修改了 `v2_product_runtime_resident_plan.py`、`tests/test_v2_native_three_source_pause.py` 和 `tests/test_v2_resident_mixed_syslog_probe_recovery_gap.py`，主题是 staged three-source explicit stop recovery。W297 必须把 L-11 与对应测试列为最新主线资产，但仍须区分 Windows 控制测试、隔离 Product 测试和真实 Electron/现场验收。

## 5. 验收证据包最小内容

每个场景至少保存：

1. `source_sha`、平台、Python/Node/Electron/Backend build ID。
2. 输入 fixture 或 Golden manifest 的 SHA256。
3. Product 请求、响应和 idempotency/generation 信息。
4. Tasks/Sessions/collection admissions 的查询快照。
5. Raw 文件和 receipt digest；解析失败也必须有 Raw 证据。
6. Facts/Current/History 查询快照及分页 cursor。
7. 进程树、Socket、文件句柄和资源预算证据（Windows 场景）。
8. 失败、跳过、环境阻断的原因；未执行项标 `NOT VERIFIED`，不能补写 PASS。
