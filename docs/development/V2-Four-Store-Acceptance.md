# NetConsole V2 四库一致性最终验收报告

2026-12-30 · I018 · Gate B **PARTIAL，保持开放**。A179 的换址复验已通过，E202 的 Windows FIT-AP 故障切片已通过。同对主备角色互换、平台条件及独立异常排空仍按各自证据核验。

初始源码与 GitHub `nc-v2` 均为 `22141e3920f015685997c1872255341f0b91ac8f`。在 `340d70a30b96ceecdc1112e418a8f7e5f0c1a4d6` 补验 Quick Ping 改址、主备地址、组织移动及 Raw 故障。A179 合入 `101066fc026e1a1884d83fed92e0eb91e910ac41` 后，S02 在该精确 SHA 的隔离工作树独立复验通过。历史证据保留来源 SHA。本报告提交只修改 Markdown，S02 生产修复由 A179 交付。

验证使用 Windows 上的隔离 SQLite、正式 Catalog API、模拟设备、回环 SSH，以及专属 NTFS CONTROL 夹具。当前源码的 Electron GUI、现场设备和现场数据为 NOT VERIFIED。

## 正式入口与事务边界

- Electron Product 进入受管 Catalog，按局点和启动绑定进入维护、采集及历史入口。Static 通过持久 Writer 和受保护的成功回执发布。设备和管理地址各有正整数 ID，来源编号与代次独立。换址关闭原地址有效期并保留地址 ID，替换分配新的设备和地址 ID，软退役保留旧引用。见 [Electron 入口](../../apps/desktop_electron/src/main/v2-product-entry.ts)、[Catalog](../../src/netconsole/backend/v2_persistent_catalog.py)、[基础契约](../architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md)、[换址](../../src/netconsole/repositories/v2_persistent_management_address.py)及[替换](../../src/netconsole/repositories/v2_persistent_device_replacement.py)。
- Tasks 在接纳事务分配 Task/Session，冻结 operation、设备、地址角色和 source/generation。父批记录子任务的原任务、会话和尝试序号。常驻 Quick Ping 新写入的轮次来源同事务登记。见 [Tasks](../../src/netconsole/repositories/v2_persistent_collection_tasks.py)、[父子日志](../../src/netconsole/repositories/v2_parent_child_journal.py)、[常驻探针关联](../../src/netconsole/repositories/v2_resident_probe_execution.py)。
- Raw 是已持久化的原始字节及收据。正式文件对核验对象身份、内容、摘要和长度，已封存的 Raw 在 SQL 回滚后保留。没有完整收据的字节保留用于核查，禁止据此发布有效 Facts。见 [Raw 文件对](../../src/netconsole/application/rail_transit/v2_persistent_raw_pair.py)、[收据核验](../../src/netconsole/storage/v2_receipt_recovery.py)。
- 常见有限采集以 Tasks 为主库，附加 History，并在持有已验证 Dynamic 写路径时附加 Dynamic。DELETE 回滚日志、事务前复核局点和 Schema、提交前验证租约。History 中的派生事实与索引、Dynamic 中的 Current 受各业务核证契约约束。有效观测、RAW_ONLY、失败、取消及未确认分别结算。网络层失败可以没有 Raw 业务字节，错误原因留在原 Task。见 [共享终态事务](../../src/netconsole/repositories/v2_persistent_collection_tasks.py)、[交换机 Facts 与 Current](../../src/netconsole/repositories/v2_persistent_switch_ports.py)、[无线资源 Facts 与 Current](../../src/netconsole/repositories/v2_persistent_fit_ap_resources.py)。
- 回放按原 Task/Session 和收据摘要读取，并复核局点、来源代次、目标和原文件。History 分页使用时点及原任务边界。恢复检查前代写者退出与持久凭证，只按可确认身份结算原任务。已结算的原任务、收据及索引精确重放为幂等。缺失或冲突证据阻止晋升或继续派发，保留原记录。见 [历史入口](../../src/netconsole/backend/v2_product_tasks_history.py)、[退出证据](../../src/netconsole/backend/v2_product_abrupt_writer_recovery.py)、[交换机恢复](../../src/netconsole/backend/v2_product_runtime_switch_recovery.py)。

## S01–S08 证据矩阵

PASS 限于表内代表场景。PARTIAL 表示存在已核验子场景和未覆盖子场景。每条历史来源仍使用其原 SHA。

| 场景及结果 | Static | Dynamic | Tasks | History | Raw | Facts | Current | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S01 新增 · PASS | 正式 POST 分配新设备及地址 ID，核对角色、组织、拒绝客户端指定 ID | 同址新增 AC 初始化无可读观测，后续建立该新身份的 Current 行 | 新任务和会话独立 | 首次采集后仅原、后继各一条有效索引 | 新收据及回显独立 | 旧、新各自的 AC、地址和会话 | 新 AC 由 absent 转为自有有效结果 | [设备新增冷读](../../tests/test_v2_runtime_metadata_write.py)、[AC 原身份与同址新设备](../../tests/test_v2_retired_ac_ip_identity_history.py) |
| S02 改址 · PASS | 直采与批量在已核证超时后均成功改址，保留设备 ID 并分配后继地址 ID | 超时、冷启、改址和后继准入未覆盖原有效 Dynamic | 原 FAILED Task/Session 及来源代次保留，后继目标通过正式入口重新准入。缺证或冲突维持 409 | 原超时索引与原 Task 一致，可跨启动查询原地址 History | 改址后原 Raw 与收据仍可跨启动回放，字节一致 | 原有效事实保留，超时不生成新观测事实 | 旧地址拒绝，后继地址按当前 Static 解析和派发 | [换址与历史](../../tests/test_v2_persistent_management_address.py)、[探针终态和改址续派](../../tests/test_v2_product_quick_ping_batch.py)、本报告 S02 复验记录 |
| S03 主备地址变更 · PARTIAL | 逐角色换址保持另一角色 ID，旧有效期关闭。同一对地址互换角色的请求被正式入口拒绝，四库和 Static 回执未变化 | 新受理范围拒绝旧地址 Current | 诊断核对实际 PRIMARY/BACKUP 地址和 Task/Session | 旧角色按观察时标签保留 | 原诊断和采集字节可回读，其他地址诊断不能冒用 | 原 AC 角色与观测证据精确匹配 | 角色互换后的首轮采集未验证 | [主/备用换址](../../tests/test_v2_persistent_management_address.py)、[主备诊断历史](../../tests/test_v2_product_runtime_ac_resources.py)、下文 S03 正式 API 探针 |
| S04 替换 · PASS | 双向后继关系和退役，原地址受保护，同 IP 新身份独立 | 后继初始没有继承的观测 | 旧任务按原身份结算，后继新 Task/Session | 原、后继分开查 | 字节和摘要按原目标下载 | 按各自设备及地址 ID 写入 | 同址新设备只显示自己的有效观测 | [同址 AC](../../tests/test_v2_retired_ac_ip_identity_history.py)、[在途交换机替换](../../tests/test_v2_product_switch_replacement_inflight.py)、[仅备用替换](../../tests/test_v2_runtime_metadata_write.py) |
| S05 改派 · PASS | 批量移动、编辑、祖先移动生成可冷读的半开归属期 | 当前位置 scope 按现归属查询 | 轨旁冻结后复核，未接纳拒绝，已接纳需先完成 | 原时间点归属保留，跨站点及旧启动拒绝 | 原有端口及 LLDP Raw/收据保持相同 | 已核证旧采集及本次有效子任务保留 | 新采集允许目标在当前组织范围内执行，旧组不再签发 | [任意时点归属](../../tests/test_v2_device_organization_periods.py)、[跨组织派发](../../tests/test_v2_trackside_organization_dispatch.py)、[FIT-AP 改派 B196](V2-Takeover-Gaps.md) |
| S06 退役 · PASS | 退役标志持久化、原 ID 保留 | 退役 AC 的活动查询拒绝，后继独立 | 常驻覆盖的退役先拒绝，停采排空后可退役，新计划只选有效设备 | 退役前记录仍按原设备查询 | 原 Heartbeat 与 AC 字节可回读 | 原 AC 业务事实仍可查 | 活动范围移除退役 AC | [常驻退役](../../tests/test_v2_unattended_device_retirement.py)、[退役同址 AC](../../tests/test_v2_retired_ac_ip_identity_history.py) |
| S07 异常采集 · PARTIAL | 故障未更改静态目标 | 写入故障、无效投影、SSH 认证拒绝和命令中断均保留原有效数据 | 超时、解析失败、事务繁忙、部分成功和取消已有证据。认证拒绝结算为 `FAILED / ConnectionError`，命令中断结算为 `RAW_ONLY` 并持久化 `FIT_AP_OPTICAL_SSH_DISCONNECTED`，明确的命令拒绝为 `FIT_AP_OPTICAL_COMMAND_REJECTED` | 回滚、异常终态、幂等修复和重试拒绝已验。认证拒绝和命令中断均精确关联本次任务和会话 | 坏收据拒绝回放，Syslog 写失败仍待排空。命令中断保留部分 Raw 和收据，认证拒绝未生成业务 Raw | 核证后才发布。两种 SSH 失败均无新增 Facts | 两种 SSH 失败后原有效 Current 和 Raw 可原样读回 | [终态事务](../../tests/test_v2_persistent_collection_tasks.py)、[交换机故障](../../tests/test_v2_product_runtime_switch_ports.py)、[Heartbeat 锁](../../tests/test_v2_heartbeat_history_busy.py)、[认证失败回环](../../tests/test_v2_fit_ap_host_session.py)、[Syslog Raw 写失败](../../tests/test_v2_catalog_syslog_stop_receipt.py)、下文 S07 正式 API 探针 |
| S08 强退恢复 · PASS | 启动绑定和原地址身份保留 | 未确认投影在冷启读回时拒绝，原有效观测保护已验 | 原 Task/Session 恢复，错误凭证保持未确认 | 原索引只修复一次，独立新轮使用新身份 | 封存原字节跨重启读回，坏证保留 | 原已证事实保留，缺证拒绝生成 | 新一轮有效结果独立，坏证不晋升 | [交换机冷启](../../tests/test_v2_ground_switch_cold_recovery.py)、[轨旁父批恢复](../../tests/test_v2_product_trackside_optical_recovery.py)、[当前值投影边界](../../tests/test_v2_product_runtime_switch_ports.py)、[D182/D184/C180 历史证据](V2-Takeover-Gaps.md) |

## Gate B 逐项判定

| 验收项 | 状态 | 证据范围 |
| --- | --- | --- |
| 八类场景全部通过 | PARTIAL | S03 PARTIAL，S07 的 FIT-AP 代表场景已通过，平台条件及独立异常排空待判定 |
| 设备身份一致 | PASS | S01/S02/S04/S05/S06；S02 仅在原终态证据完整时发布后继地址 |
| 任务身份一致 | PASS | 任务/会话关联、源代次、父子与精确读回 |
| Raw 可靠持久化 | PASS | 封存、重启回读、坏证拒绝及 Raw 写失败保持未确认 |
| Facts 幂等生成 | PASS | 合法事实关联原任务，回滚保护、缺证拒绝及重试缺索引修复 |
| Current 更新正确 | PASS | 同址新设备隔离，已验证的失败和未确认投影保留有效值 |
| History 可追溯 | PASS | 原设备、地址、角色、任务、会话和收据精确分页及 Raw 回放 |
| 异常恢复正确 | PARTIAL | 连续强退、SQLite 锁释放、S02 原超时终态及后继续派已验证。S07 FIT-AP 断连和命令拒绝原因已持久化，Syslog 异常排空仍按 Gate A 单独核验 |
| 重启后数据一致 | PASS | S08 原任务、Raw、Facts 及 Current 定向验证，含历史实际受管 Backend |

## 本轮测试与历史证据

证据文件保存在项目隔离验收目录的 `test-data/NetConsole/_evidence/I018-four-store-gate/`。表内批次的 `result.json` 保存完整选择，常规 pytest 批次另有 `results.xml`。执行入口为项目虚拟环境的 `python -m pytest -q -ra -p no:cacheprovider --junitxml=<对应证据路径>`，并使用唯一 `NETCONSOLE_TEST_TASK_ID=I018-four-store-gate`、独立 run ID 和被检工作树的 `src`。Quick Ping 改址复用此前探针，其路径为 `ROG-I-four-store-continuity/364f118e4-deadline-cutover-probe-01a2c6b0/reproduce.py`，命令为 `python -B <该探针>`。

| 批次 | PASS | FAIL | SKIP | 范围 |
| --- | ---: | ---: | ---: | --- |
| `22141e392-identity` | 53 | 0 | 0 | 新增、角色换址、组织、退役和替换 |
| `22141e392-evidence-recovery` | 58 | 0 | 2 | 交换机/Syslog 和 AC/轨旁恢复、Quick Ping 冷读；需显式 NTFS CONTROL 的两例由 340d70a30 补跑通过 |
| `22141e392-organization-switch` | 36 | 0 | 0 | 组织时点、端口 Current、终态和精确历史 |
| `22141e392-common-transaction` | 40 | 0 | 0 | 跨库提交、SQLite 锁、收据、部分成功和超时终态 |
| `22141e392-deadline-cutover` | 0 | 2 | 0 | 非本机 Quick Ping 单次及批量超时后的精确改址 |
| `340d70a30-control-raw-faults` | 9 | 0 | 3 | 真 NTFS CONTROL 两例、Raw 收据和 Syslog 停采；AC Mesh 三例要求 POSIX 私有收据目录 |
| `340d70a30-organization-transport` | 5 | 0 | 0 | 组织改派前后准入及真实回环 SSH 认证拒绝/连接看门狗 |
| `340d70a30-role-history` | 24 | 0 | 0 | 双角色各自换址、AC 主备诊断及同地址退役历史 |
| `340d70a30-deadline-cutover` | 0 | 2 | 0 | A179 修复前复现 S02 |
| `340d70a30-s03-s07-verified` | 3 | 0 | 0 | Catalog 拒绝同对地址角色互换，FIT-AP 光衰认证拒绝和命令中断的正式持久链 |
| `101066fc0-s02-cutover` | 2 | 0 | 0 | A179 合入后独立跑 `verified-prefix-cutover-direct` 与 `verified-prefix-cutover-batch`，含拒绝缺证、原 Raw 回放与后继派发 |

S03/S07 补验使用上述隔离证据目录中的 `probes/test_i018_gate_b.py`，增加 `-p conftest -s`，最终退出码 0。首次试跑对 `RAW_ONLY` 的 HTTP 状态预期错误。第二次三个断言成立，但 Windows 捕获文件占用导致清理未正常退出。仅最终批次计入通过数。

历史受管 Backend 单独计证。D182 `339c3035ebb85376a6f2e290053cb7074b755bbf` 核验 SQLite 读锁、终态与后继续派，Windows 受管 6 PASS。D184 `33a8eca97c47549810b0882356157c65836ab766` 核验交换机/Quick Ping 认领后连续强退，Windows 受管 8 PASS，D182 锁窗口回归 4 PASS。C180 `d8e19adadf984af651d8a629a66d436ccaf8e336` 核验坏证保全与其他合法父批恢复，Windows NTFS 隔离 107 PASS、受管子进程 2 PASS，坏父批维持 `DRAIN_PENDING`。详见 [接管账本记录](V2-Takeover-Gaps.md)。

## 关闭条件与责任

- **S02，A179，已通过。** 修复前两个 SHA 的原 `Task/Session=(1,1)`、`device/address=(33,23)`、PRIMARY、`source/generation=(1,1)` 均已结算为 `FAILED / QUICK_PING_NATIVE_DEADLINE`，Tasks、History 一致且原 Raw 冷启可读，Catalog 仍误返 409。A179 合入后用主线精确 SHA 独立复验。直采和批量均在原 Task、专用准入、启动回执和 History 精确一致后成功改址。原 Raw 字节和 Dynamic 内容保持一致，旧地址预检 403，新地址预检和实际启动 200。共享错误码错误、History 观察时间不一致、专用准入地址不一致、启动回执缺失或仅存专用 FAILED 行均保持 409。验证使用隔离 SQLite 和测试探针执行器。入口见 [管理地址排空](../../src/netconsole/repositories/v2_persistent_management_address.py)。
- **S03，D188 后端、B200/B201 Renderer，PARTIAL。** 历史主线探针验证单角色换址不会覆盖另一角色，同一对管理地址的互换仍待后端合入。D188 的隔离验证复现两项机器包问题：仅投影当前角色会丢角色历史，已完成的纯 Static 包在互换后重放会与当前角色冲突。退出条件为保持两个地址 ID、维护角色有效期、用旧角色回读 Task/Raw/Facts/History、用新角色完成首轮采集，并验证凭据连续性、旧计划复核令牌和已完成包幂等。B200 已推送 `6dfc7fcdbf2ce607628a0fe501ace0a45ee46a2d`，等待后端联合验证。B201 `31c0fa82938c8de0a446943240f576d9e9718b3a` 已按已批准范围的原角色预填 [Ground 历史回放](../../apps/desktop_renderer/src/views/rail-transit/GroundNativeHistoryPlayback.vue)，Catalog 验证设备、地址身份；直接选设备发现原角色仍缺生产入口证据。[Catalog](../../src/netconsole/backend/v2_persistent_catalog.py)
- **S07 复现基线，C/D 采集 Owner，ROG 复核。** FIT-AP 光衰正式入口通过真实回环 SSH 验证了认证拒绝和命令中断。认证拒绝返回 503，原新 Task/Session 结算为 `FAILED`，任务准入错误码为 `ConnectionError`。命令收到部分回显后断开，返回 200 `raw_only`，原新 Task/Session 结算为 `RAW_ONLY`，部分 Raw、收据与原任务关联可核证。两条路径均释放连接、保留原有效 Current 和原 Raw，未发布新增 Facts。命令中断的 `collection_admissions.error_code` 为 SQL `NULL`，该基线任务结果缺少断连原因。E202 `a2a0b4348bf5d1bcbcbfddee72a738747f787291` 已在正式候选通过 173 项 Windows 定向测试及 2 项回环 SSH 复验，保留 `RAW_ONLY`、部分 Raw 和收据、原有效 Current 与 History，连接已关闭，Facts 无新增。两套 JUnit 分别在 `E202/a2a0b434-optical-mainline/results.xml` 和 `E202/a2a0b434-s07-loopback-mainline/results.xml`。Windows 跳过的三例 POSIX AC Mesh 脚本仍待在受支持环境补证。见 [FIT-AP 光衰结算](../../src/netconsole/backend/v2_product_fit_ap_optical_approval.py)、[光衰响应](../../src/netconsole/backend/v2_persistent_fit_ap_optical.py)、[AC Mesh 故障用例](../../tests/test_v2_ac_mesh_link_product.py)。

测试工具已回收通过批次的专用夹具，两个改址失败的最小复现及收据保留。现场 V2 设备、Windows Electron GUI、生产数据及长稳验证独立记录。
