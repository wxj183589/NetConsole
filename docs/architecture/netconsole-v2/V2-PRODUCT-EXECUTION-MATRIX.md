# NetConsole V2 全项目研发与验收台账

> NetConsole V2 是唯一正式产品，研发与集成以 `nc-v2` 为准。产品决策要求 V1 停止日常及现场生产使用，终止独立功能研发和并行业务维护，仅保留为成熟业务迁移参考和历史归档。现场停用、末次采集和数据库写入仍待核验，详见 [V1 退役路线图](../../development/V1-Retirement-Roadmap.md)。冻结的 `main`、V1 仓库、历史提交和原始数据继续保全。V2 的正式产品、Windows、现场及 RC1 验收仍待完成。V1 历史数据正式导入暂缓，当前业务接管继续推进。

> 当前 P0 以[整数身份底座](V2-INTEGER-FOUNDATION.md)和 V2 正式业务闭环为准。V1 历史数据正式导入及对账暂缓到后续验收阶段，保留原件；现有隔离验证记录只作为历史证据，不表示当前导入任务进行中。禁止 V2 复用 V1 旧库运行、以 UUID 作为新业务主键或建立永久兼容链。旧版轻量包协作留在 P2。车辆质量只使用有可信分母和时间证据的观测。

## V1 → V2 单机业务接管矩阵

轨旁 AP 光衰父任务沿用正式预览的组织、下级范围和管理地址角色。AP 名称按 SQLite 预览的子串规则筛选，派发身份由 Static 的整数 ID 确定。预览后的 AP、关联 AC 或 AP 管理地址发生变化时，启动拒绝并要求重新预览。无名称筛选时仍按原范围包含交换机端口和 LLDP 子任务。自动化验证独立于现场采集和 Windows GUI 验收。

按最小可操作业务判定。`NOT_IMPLEMENTED` 未实现，`UI_ONLY` 仅页面，`BACKEND_ONLY` 仅后端，`TEST_ONLY` 仅测试路径，`PARTIAL` 已接管部分流程，`INTEGRATED` 正式路径已连通，`VERIFIED` 已用真实数据完成业务验收。表内状态不替代下方历史阶段证据。

以 AC MESH 为例，正式采集经 `requestV2NativeCollection` 和 Electron 白名单桥提交，适用操作受运行范围约束。常规查询由 Renderer 的 `apiRequest` 携带桌面会话调用 FastAPI，须分别验证桥接操作和页面回读。表中后端简称对应 `src/netconsole/backend/v2_persistent_*.py`。每条采集链还要按同一局点、整数设备和任务核对 Raw、Facts、Tasks、History，缺一项就保留验收缺口。

| V1 成熟操作 | V2 正式入口与后端 | 存储与证据 | 状态 | 下一项验收 |
| --- | --- | --- | --- | --- |
| 组织、设备、地址、端口、配置 | `DeviceManagementRouteView`、`DeviceArchiveListView`、`ConfigCollectionEntry` → catalog_writer、config_snapshot | Static 整数身份、配置原件 | PARTIAL | 隔离桌面 TEST 空模板保存、批量新增及重开已通过。人工 Excel/WPS、重复导入与冲突保护待验 |
| AC、FIT-AP、光衰 | `WirelessWorkbenchView` → `AcManagementView` → ac_resources、fit_ap_resources、fit_ap_optical | Dynamic 资源事实、History 光衰 | PARTIAL | 批量采集后按 AC 回读原始证据及历史 |
| 交换机、LLDP、轨旁 AP | `TracksideApBusinessView` 的 V2 模式 → trackside_ap、switch_ports、switch_lldp | Static 关联、Dynamic 观察、端口证据 | PARTIAL | `68a10b663` 增加复合父任务子项按准确整数设备/地址/角色读取 History 和已绑定 Raw 的页面入口；页面定向测试 192 项通过。仍待 Electron GUI、真实 History/Raw 数据及布点查询/导出验证；缺测和身份冲突保持未知 |
| MESH、MR、AP 连接 | 地面无人值守中的 `AcMeshLinkPage`，车载 MR 归档和无线通信历史中的 `NativeMrArchiveWorkspace` → ac_mesh_link、mr_mesh_link、history_index | 原始日志、观测索引 | PARTIAL | 翻页、断链和离线回放，快照不得充当连接事件 |
| Quick Ping、Heartbeat、无人值守 | `GroundUnattendedEntry` → `GroundNativeEntry` → unattended、quick_ping_control、heartbeat | Tasks 终态、采样及归档 | PARTIAL | 新运行取得受信授权后，按本机来源和代次分页检查待确认的 Quick Ping 任务，核验已提交的 History 与原 Raw 后补写 Tasks 终态。缺证或坏证的任务保持原状态，后续页继续检查。没有旧运行关闭证明时，仍由启动器拒绝轮换。其余异常恢复、停止、回放和导出继续验收 |
| Syslog 收取与历史 | `GroundUnattendedEntry` 的 Syslog 页和 `GroundUnattendedReplayView` 的 `GroundNativeHistoryPlayback` → syslog_control、history_index | 原始封段、按地址过滤的事实 | PARTIAL | 隔离 Windows Electron TEST 已验证双协议端口冲突、手动重开、本次封存预览及 UDP 冷重启后分页与原文导出。正常正式启动、TCP 冷重启及现场验收待完成 |
| 任务中心只读副本历史 | `JobCenterView` → `PersistentTaskHistory` | 允许历史读，限制原件操作 | INTEGRATED | Windows 桌面实测副本与正式局点切换 |
| 车辆通信质量与历史 | `GroundUnattendedReplayView` → `GroundNativeHistoryPlayback` → `GroundNativeCombinedHistory`、`nativeHistoryQuality` | 采样时间、区间与分母 | PARTIAL | 对账站间区间、丢包和缺采，不推算在线率 |
| 真实历史逐站导入并在正式页面回读 | 一次性工具与产品查询分开验收 | 四站 Static 转换、设备与 AC 分页核对、探测原文对账、WMESH 隔离导入 | PARTIAL | 完成正式启动及 History 回读，验证中断恢复与局点切换。隔离证据见下节 |

本表长期滚动维护产品阶段 R0–R3，不是发布证书，也不是[原始架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md)的原 R0–R9 路线编号。唯一交付分支为 GitHub nc-v2；main 保留、不合并、不改。既有 [C15 34 项模块清单](C15-module-migration.md#34-项台账)覆盖 M01–M34（KEEP 6、REUSE 13、REFACTOR 13、REPLACE 0、DEPRECATE 2），是旧路径、长期处置及逐模块原验收条件的权威。本表按 ID 连接，不重做 G03 全量审计，只补最新证据、缺口和依赖，迁移决策不是切换授权。

状态：NOT_STARTED 未开始，IN_PROGRESS 进行中，ISOLATED 仅隔离入口，PARTIAL 局部接入，PASS_WITH_EVIDENCE_CAVEATS 指定证据边界下通过，PASS 指定验收通过，BLOCKED 有先决阻塞，ACCEPTED 完整产品/现场验收已签，LEGACY_RETIRED 旧入口确已退役。默认、Windows、现场、退役各自取证；无证据不推断通过，不以提交数估算进度。

## 四站真实数据隔离验证

- **Static 与 FIT-AP**。`5885a4300` 完成四站隔离转换，纳入 298 台旧版设备。2,629 条 FIT-AP 资源中，1,633 条纳入，993 条因局点冲突隔离，3 条因缺少物理 MAC 证据隔离。重复导入被拒绝，四库 `quick_check` 和外键检查通过。
- **设备及 AC 管理页面**。用 `10dd5c56d` 构建 Renderer 和 Electron，在真实隐藏窗口中使用 TEST 只读租约。设备页此前在 8 页逐台核对了 298 台设备及其 453 个地址。本次在有 950 条 FIT-AP 关联的局点复验，从 AP 详情返回 AC 列表后保留已浏览的 600 条，续读 950 条顺序一致；仅从首批 100 条开始时，仍能精确搜索第 950 条，从详情返回时保留查询条件。设备页 30 次 API GET，四站 AC 管理 88 次 API GET，AC 管理 22 页逐页同序核对全部 1,633 条关联，在线状态仍为未知。四库字节未改变。链路经过正式 preload、路由、IPC、API 和 SQLite，窗口及租约由测试注入。完整正式启动仍待验收。
- **设备 CSV 与 AC Excel**。`fcfc46d8` 的真实 Electron 隐藏窗口按四站 TEST 只读租约保存并回读实际文件。设备 CSV 全量 1,931 行，逐条核对 453 个管理地址及主备角色。按已应用的 FIT-AP 筛选分别返回 2、680、950、1 行。导出请求没有未应用的搜索草稿或分页游标，取消未写文件且未增加导出 GET。5 个非空 AC 的 Excel 共 1,633 行，顺序及局点、AC、AP 名称一致，未取证字段留空。沿用 `10dd5c56d` 的 Main/Preload，保存对话框由测试控制，四库字节未改变。原生保存对话框及正式启动仍待验证。
- **设备详情逐台复验**。用 `3f50fa211` 的 Renderer 和 `10dd5c56d` 的 Main/Preload 在真实隐藏 Electron 窗口逐台打开详情，再按 Esc 关闭。四站 8 页共 298 台旧版设备，名称及 453 个管理地址的主备角色全部匹配，338 次 API GET 均成功，四库摘要不变。站点范围由 TEST 只读租约提供。真实样本没有同一角色配置多个地址的设备，该场景和完整正式启动均未验收。
- **旧交换机观测与原文引用**。使用 `ab4042eb5` 在四站复验 18,035 条同局点观测。15,339 条旧盘符引用保持未打开，1,150 条无引用，1,546 条符合精确相对路径约定。独立 SQL 汇总与引用分类一致，离线查询抽查 404 行，结果未披露原文路径或采集批次标识。精确相对引用中，16 条对应 8 个缺失文件，1,530 条对应本机 14 个文件。按 362 页复核共 5,820,491 字节及摘要，只证明本机读取时的内容一致性。未证明观测与这些原文存在历史因果关系，未写入 V2 原生历史。合成反例另验证了列表和精确读取都拒绝异常字段类型及内嵌 NUL。
- **Quick Ping 与 Heartbeat**。四站 Quick Ping 用 `6659d9d0b` 完成 6,184 条、62 页原文对账，3,134 条成功，3,050 条报告失败，核对了原文、RTT、半开时间窗和去重。隔离测试通过 `4f6ee46cf` 核对 744 条、8 页 Heartbeat 未绑定记录，两个来源目标及原时钟明确，原字节、行号、偏移和相邻 UTC 时间窗一致。由于缺少可核验的历史主备角色，保留原文并维持未绑定。两类离线对账均未写入原生 History。
- **V1 Quick Ping 与 Heartbeat 完整段离线核验**。主控在 `bdfe78911188393fff7b4dde9ae3238b932bba72` 对四站 Ground 的 Quick Ping 和 Heartbeat/Fleet Ping 的 gzip 与 NDJSON 原件逐段核验。852 件中跳过 108 件同摘要副本。740 段共 481,682 行、5,268 页，逐页确认原字节及偏移。Quick Ping 101,754 行全部精确绑定，包含 61,284 行成功与 40,470 行报告失败。Heartbeat 379,928 行缺少可核验的历史主备角色，仅保留只读未绑定原文，不能据此推算在线率。另 4 段有 8 处重复坐标，整段拒绝，38,813 行未计入通过数量。四库保持不变，未写入 V2 原生 History。正式历史页回读、导入及现场验收仍待验证。
- **V1 探测重复坐标复核**。用 `f29ca28a035159a33e310b30c75634fb4eed4052` 复核 11002 原有拒绝的 4 段。8 处重复坐标中，7 处原文不同并存在 RTT 冲突，另 1 处为相同字节。保持整段拒绝和原件，四库不变，未导入。证据 `duplicate-check-11002-f29ca28a0.json` 的 SHA-256 为 `eea837245633735d4648dc3094b8e36f14a756f8caf323a4502e7bd5b9086234`。
- **V1 Syslog 四站离线原文对账**。用 `d1b53ef8979d50aefe33fc8ebb34b0aa4746755f` 校验 28,774 条原文、facility 和 severity。11001 无样本，11002 有 3,934 条已登记 TCP，11003 有 3,940 条已登记记录（TCP 3,938、UDP 2），11004 有 20,900 条缺少登记与传输协议，仅作诊断。四库保持不变，未推断身份，未写入原生 History。证据文件 `syslog-v1-11001-d1b53ef89.json`、`syslog-v1-11002-d1b53ef89.json`、`syslog-v1-11003-d1b53ef89.json`、`syslog-v1-11004-d1b53ef89.json` 的 SHA-256 依次为 `48bf3db913e8d8de4ea9e24385201c77cb4cb9f4ed6afa280774bba0e4574301`、`2a660b5105131c85615b19beabeb9792eea058651833b0edf2f69d72c7d48471`、`043881480f3e4bb072694b11630d200ae34534b8d5f2734a842c39b134953053`、`902bd53a86ac8c5c9cdad5453070a0d26719fca599bc6d3723e6414b39af91e5`。
- **WMESH 隔离导入与 API**。四站 TEST 导入 2,258 条记录，全部保留为 `UNMAPPED`，覆盖 37 段。独立进程冷读确认原文、来源和纳秒时间一致，幂等重放未修改 History。使用 `a1219ef6a` 在同卷 TEST 中注入与核定收据绑定的 CONTROL 证明、只读租约和 ACL，实际 `/history-index/syslog-unassociated-facts` 查询 41 页，覆盖两个空站及五个来源 IP。核对接收纳秒、端口、设备自报时间、分页、相邻 1 ns 时间窗与跨站拒绝。四库、Raw 和收据保持不变。去敏报告摘要为 `8a0a22964510d241ea7ce73bafba2482bb82f305fd1236f090b7e798d2678b54`。
- **WMESH 真实 Electron 回放与导出**。使用 `718a31da3` 的干净 Renderer、后端及 Main 源码，沿用源码一致的 `10dd5c56d` Preload。在隐藏窗口逐步进入归档回放、Syslog 未关联来源，通过日历选择范围并遍历五个来源 IP。74 页共 2,258 行，逐行核对接收纳秒、IP、端口、协议、V1 转换来源、未关联状态、自报时间和解析状态，98 次 GET 均成功。随后实际保存并重读两站五个来源的 5 份 JSON，逐条对账 2,258 条记录和 447,949 字节原报文的 SHA-256、收据、时钟、端口与空身份。两次取消均未增加下载请求。导出沿用同版 Renderer，后端包含正在验证的 Syslog 停止恢复修改，导出与历史模块没有差异。回放和导出均使用 TEST 临时证明及只读租约，保存对话框由测试控制，四库及 Raw 未改变。正式启动和原生保存对话框仍待验证。
- **任务中心异常退出读回**。在同一版 Electron TEST 隐藏窗口打开任务中心，查询其他网络设备任务。在缺少上一轮关闭证明的合成场景中，MR 显示运行中，名称、地址和采集时备用角色匹配，未出现 Raw 动作。13 次 GET 均成功，四库未改变。该分项使用注入的 TEST 只读租约，完整启动、任务恢复及现场验收仍待验证。

- **V1 MR 原始日志与解析**。用 `431c9bf31` 的只读工具和 `5e00072a6` 的解析器逐站复核，四站目录索引分别为 0、5、18、7 条，第一站缺少目录库。30 份日志的原文和解压内容摘要均匹配。两份按同一 MR 库的年月路径精确定位，4 个无索引文件未绑定会话。文件共 89,791,374 字节，解压为 378,366,470 字节，站内未发现重复摘要。离线解析得到 1,796,345 条观测。28 份与旧计数一致，1 份原标记不可读且无旧计数，本次读出 112,221 条，另有 1 份从旧计数 113,074 条变为 99,581 条。逐条核对确认该差值来自 13,493 条无效槽位或主链失效快照被排除，原文保留。29 份时间范围匹配。此项未导入 V2 History，未验证 AP 区间、正式回放和现场采集。

- **V2 桌面 MR 原始日志预览**。主控用干净的 `66c3562bc` 以 V2 产品模式构建 Renderer（`1.6.0-dev.0`），配合同源 Main 与实际 Preload，在 Electron TEST 隐藏窗口从“新建页面”打开“MR 原始 MESH 日志预览”。三站分别核查 5、18、7 份日志，30 份原文和解压内容的双摘要均逐份匹配，27 份从首段显示观测表格，其余 3 份点击查找后首次命中原始行 52307、53623、3510，与此前的独立全文解析逐份一致。60 次 API 请求均成功，三站各自的四库摘要不变。此轮使用注入的 TEST 临时只读租约与自动文件选择。正式启动、手工选文件、History 导入、AP 区间与现场采集仍待验证，整项保持 `PARTIAL`。

- **V2 桌面 Syslog 配置与双协议重开**。主控用 `5f9f0aceb6a08f64d4d9986ebc468365a39cbf35` 的产品模式 Renderer 配合 `5bbfdb1b6f6c35252126ec80799427feac162ec8` 的后端，在 Windows Electron TEST 隐藏窗口注入测试租约与 pin。实际回环 TCP、UDP 端口同时被占用时，启动返回 503，状态确认侦听资源已释放。经正式地面无人值守的 Syslog 页修改并保存配置，保存后未自动启动。手动重开后，TCP、UDP 各一条原始消息可见，停止后历史 API 成功读回两条。普通租约下固定封段的查询范围仍为空，需另行复验。尚未覆盖完整正式启动、冷重开固定封段、安装态或现场验收。

- **V2 桌面设备空白模板及批量导入**。主控使用 Renderer `c810db096079c6b0f72fcdd88cc47c9bb63f9df5`、后端 `01f4a209baa22253e6b361862efb9e7cc956bf67`，通过两次真实 Windows Electron TEST 隐藏窗口和正式 Main IPC 完成闭环。先取消保存，再成功保存空白模板，只有一次模板 GET。空模板预览禁止提交。使用 openpyxl 填写设备名称 0007 与主备地址，选择未分组后预览、确认，只写入一次，回执、重新打开后的页面和数据库一致。仅 Static 产生预期变化，原有设备及其他库未变。使用隔离四库、模拟入驻租约和 ACL，另存对话框选择与导入文件选择均自动化，未用人工 Excel/WPS 界面验收。证据 `excel-reopen-01f4a209b.json` 的 SHA-256 为 `6ec15a582b3b9d1a7ade018cfcdb4ec24d6a583e5d817a5662be6081b4721fcd`。

- **V2 桌面 Syslog 本次封存预览**。主控用同一干净提交 `f29ca28a035159a33e310b30c75634fb4eed4052` 的 V2 产品模式 Renderer 和后端进行 Windows Electron TEST 隐藏窗口验证。TCP 与 UDP 回环端口实际占用时返回 503，状态为 UNAVAILABLE 并确认已释放。经正式地面无人值守的 Syslog 页保存新端口后未自动启动。手动启动后通过两种协议实发原文，停止后本次封存预览显示 2 / 2。独立 API 核对双协议原文与已关闭存储一致。运行使用模拟 ACL、入驻租约和桌面模式，尚未验证跨启动的完整 History、正常正式启动、安装态或现场。证据 `syslog-preview-f29ca28a0.json` 的 SHA-256 为 `43591f8531ce17040953729a47e6bbbba6f90093d5529dad7a3de5cbf831bef4`。

- **V2 Syslog 原生收取、冷重启和桌面原文导出**。主控在隔离 Windows CONTROL 上使用真实 NTFS 登记和启动票，两个不同 Python 进程采集、关闭并轮换启动票。两轮沿用 `6d86b4c23280cd5d28f6a43a3169a331aeeee0f2` 产品模式 Renderer。单条回归由 `be458737a2238ff29d874a9171b7152e73c1eec3` 后端和 Main 验证。160 条回归由 `bdd25c096d8550566ee8259bc1e362674060bd9b` 后端和 Main 验证。后者采集真实回环 UDP，停止后本次封存预览显示前 128 条。冷重启后，在真实隐藏 Electron 窗口从地面无人值守进入 Syslog 完整历史，按设备、管理地址、时间窗顺序翻阅 5 页共 160 条。先取消再保存，只发起一次导出请求，逐条核对原始字节、SHA-256 和身份。两轮四库摘要均保持不变。窗口操作、另存路径和 HTTP 启动受测试控制，正常正式启动、安装态和现场验收仍待验证。证据 `cold-syslog-gui-be458737a.json` 和 `multi-syslog-gui-bdd25c096.json` 的 SHA-256 分别为 `6914b2e59703270504947d15c6026d9ab6b201d667a139e7ac52d2a406b0e1a6` 和 `1ac7743f999767ada509ec6302786c9f24d583f0121c8df8f408ed7e17d261d8`。

一次性工具及适用边界见[存储维护说明](../../../scripts/storage/README.md)。上述结果保留逐站隔离和来源限制，尚未覆盖完整正式启动、全部历史页面或现场验收。

## 长期研发执行规则

- 在既有授权、架构和安全边界内，执行方自主决定常规环境、依赖、工具版本、实现、构建、测试和兼容方案；优先简单、可靠、可维护的方案。
- 先分清阻塞来自用户要求、操作系统或平台强制限制、实际技术依赖、必要安全或数据完整性，还是可选建议。可选建议（包括内部构建签名、非必要证书或商业服务）不替代准入门，也不得无故阻断工作。
- 先定位原因、查官方资料与成熟方案、验证授权范围内的替代做法，再自动恢复。不重复无效操作；真正的阻塞单独留证并保存成果，立即调度其他独立任务，解除后自动恢复。
- 仅新增付费、重大架构或需求决策、无法恢复的数据删除、生产或现场操作、变更系统安全或信任、超范围或重大不可逆风险、确需外部资源/账号，或平台要求本人确认时升级给用户。等待期间不停止不受影响的任务。
- 不降低正确性、完整性、可靠性或指定本地模型与推理等级；不绕过平台限制，不虚报验收、不改 main、不扩大授权。任务创建、只读分析、编码、原生验证与正式交付分别记录。

## V2 专用开发与迁移数据根

- ROG 的 `D:\NetConsoleData-dev-v2` 是正式 V2 架构的长期开发业务根。通过启动进程的 `NETCONSOLE_DATA_ROOT` 指定，不写入安装默认值；生产与开发共享核心数据协议、结构和生命周期。旧 `D:\NetConsoleData-dev` 保留供旧版运行、迁移、对照。两根均不初始化为 TEST、不自动重建、不作缓存、中转或清理。
- 自动化、故障注入、合成、迁移演练及一次性数据库仅进 Workspace 的 `test-data/NetConsole/_runs/<task>/<run>`。外置测试根登记及 `NETCONSOLE_V2_TEST_HOME` 已停用；此前遗留的标记、演练或脱离副本原位保护，核实可恢复后另行归集，不混入正式局点。
- 正常 Electron 可读取进程级路径，但目前不能以换路径冒充持久 V2 接管；必须先验证正式 V2 启动及升级契约，未通过前不在新长期根启动旧兼容业务或填充示例。只有通过正式门禁的业务才登记为接管。
- 实体布局沿用现有 V2 仓储：Static、Dynamic、Tasks（Jobs）、History 四 SQLite，配合 Raw 文件、Facts/Derived 与 Archive；不为逻辑分层另造重复数据库。兼容站点创建仍有旧库，桌面 Electron、原生 Raw 和其他用固定 Workspace 根的采集入口不据此升级；应逐入口迁移后验证。
- 真实旧数据仅从业务已核实的单站输入做本机一致快照或正式导入。SQLite 只读连接也可能创建 WAL/SHM；旧根不得直接用此方式获取副本，优先使用已经核验的离线导出或不向原件写入的快照。不得把裸主文件当完整副本；任务结果不可代替整个站点，不混杭9/杭10，不迁同名误放包。各任务使用不同子目录，未核验时保持原件和目标可恢复。
- Task Center 隔离迁移按原主键保留退役记录（任务 ID、退役时间、原因），与在册任务冲突或候选多出退役记录即拒绝。先迁退役记录并存批次游标，结束逐行对账；重开正式任务仓库仍禁止重新记录被退役的任务。合成证据不等于杭9/杭10整站迁移。

## 主任务与验收依赖

| 阶段 | 模块 / 任务编号 | 状态 | 旧版能力 → V2 实现和测试证据 | Windows | 现场 | 阻塞 → 下一步 | 正式 SHA 或证据定位 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R0 | Git、架构与台账 PC-00 | PARTIAL | 旧版历史保留；单 nc-v2、Git 对象可恢复、ROG 正常快进和独立回读；C15 全 34 行及现有 12 门 | ROG 实际中转；完整 L4 未通过 | 不适用 | 固定 HEAD、父树、证据来源、合同版本；仅补缺证 | [C15](C15-module-migration.md)、[原架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R0 | 数据分层、身份与旧依赖 PC-01 | PARTIAL | 旧 SQLite/文件兼容；Raw/Facts/Derived、Static/Dynamic/Jobs、稳定身份与局点隔离已有底座 | 分项隔离 | 未验 | 核对事实源、兼容读取和所有者。F 可逐模块退役已替换的旧运行源码；保留仍有效的历史读取、迁移和数据 | [原架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R1 | Windows Syslog PC-10 / A/W | ISOLATED | 旧 Ground Syslog 仍默认；真实 UDP→私有 NTFS Raw→WAL/FULL 回执，三点进程中断保全。副本核验 0/0/1，拒错代次、摘要、范围；当前 Windows 22 项、Linux 32 项（4 Windows 专项跳过）。`8ea8bce6` 将原接收来源与 Raw 回执绑定；`7298d5aa` 仅对同一 TEST 接收器干净关闭的已封段原件整批只读核验，旧版或混合回执只给汇总 | ROG 真实隔离；未验原件冷恢复、断电或 Electron 正式装配 | 未验 | TCP 优先、UDP 兼容，默认 0.0.0.0:514 两者同开，共用端口可改，单协议失败显示部分可用，接同一整数 Raw/Facts；先复用分帧和统一接收，再完成真实 Windows 双协议、Electron、排空归档及重启读回。见 [PC-10 传输契约](C01-collection-engine.md#pc-10-syslog-tcp-优先-udp-兼容)；不提前切默认 | 14ab43d4ac6b892675f3e9e610bed3a0954ff3bb |
| R1 | Quick Ping PC-11 | ISOLATED | 旧手动采集/历史；真实 worker + 合成 fping 已核进程退出、停机排空和切站拒旧。隔离回执将 fping 进程原字节与解析时间、超时在同一确认事务中持久化；`cfe6fe25` 使写入和缓冲刷新成功后才更新统计，Windows 写入失败和仓储定向 10/10；不是 fsync 回执 | Windows 本机回环已验旧 API → 实际 fping → 停止及冷读历史（`f293e17e`）；新回执未接入 Windows 产品 | 未验 | 固定真实产品进程、局点及目标身份；验证 Windows V2 Raw 和 A→B→A。旧历史不是 Raw | [C15 M11](C15-module-migration.md) |
| R1 | Heartbeat / 基础采集 PC-12 | ISOLATED | 保留旧驻留路径；隔离分片有 Raw 与回执、GAP 不填零；Windows 私有 TEST 句柄已验证 Raw 先同步、回执与原计时同事务、封段与正常关闭后的重开。固定本机回环已走实际随包 fping；关闭后整批证据可通过受认证的 Ground 历史 TEST 接口读回。无真实设备或异常 WAL 冷恢复证据；未确认尾部禁止封段。终态落盘未确认时禁止假停用或提前重启 | Windows 本机 3 次真实回环探测；受保护历史 1 项 NTFS 和 7 项产品回归；不代表驻留全模块通过 | 未验 | 依赖 PC-10/PC-15；调度、身份/重试/故障恢复先取证，不把历史当实时帧 | f812f405fe3d83e922d701145d3f40741a97fe62；[C15 M12](C15-module-migration.md) |
| R1 | 轨旁 AP/AC PC-13 | PARTIAL | 旧交换机/AC/FIT-AP、LLDP/光衰；无规划可用，Vue/XLSX 同序 12 列；显式零/迟到及首次发现有定向证据；AP 主表分组筛选与显示用同一份结果，明确空组不以旧组填补；成熟轨旁页现支持整站 AP 范围预览和显式确认，进入 V2 有界光衰 Worker，逐目标回传 `observed` / `raw_only` / 未确认状态及 Raw receipt 摘要 | `TracksideApBusinessView.test.ts` 192/192；`test_v2_product_runtime_optical.py` 39/39。均为当前 `e3c83b7e` 源码的定向自动化证据，不是实际 Electron 窗口或现场采集 | 未验 | 受信 Raw 到整站光衰 Worker 的代码与隔离测试缺口已闭合；杭9/10 独立保留缺证；V5/V9/ZTE/真实设备、实际 Electron 和 Excel/WPS 分别取证 | e3c83b7e3165c1289767ed00cac7fc0a32a2cb09；[C15 M07/M09/M23](C15-module-migration.md)、[原架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R1 | 地面无人值守 PC-14 | PARTIAL | 旧实时/停止归档/回放；隔离 HTTP 覆盖目标、重叠、晚到、ZIP、Raw 缺口及只读终态；ZIP 已就绪但终态回执未写时，冷恢复保留已记录的原件清理状态（不重删）；隔离产品关闭后旧入口拒绝新的采集和回放，已接纳同步请求不据此认定排空；`392907de` 冷恢复仅在结束运行与同运行 FINALIZING 回执完全吻合时保留具体 Syslog 失败码，不造 ZIP 或判 READY（Linux、Windows 各 6/6） | 未验全源 Windows 正式链 | 未验 | 依赖 PC-10/11/12/15；普通 STOP 不是 READY，手动 Quick Ping 仍独立，不承诺全源一键归档。Windows 隔离单路验真仅比对受信终态记录与原接收器全部封段回执；空记录、未确认尾部、部分封段或来源不清不算成功；不写终态、不恢复重启、不改变入口。仅对已关闭且来源齐全的同一隔离 Syslog 原件，可用接收器登记的文件身份和双摘要脱离接收器对象重新核验；未接冷启动登记消费 | [原架构矩阵 T16](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R1 | 统一采集引擎 PC-15 | PARTIAL | 旧 Ground supervisor 默认；显式 COLLECT_ONLY、STANDARD、回放及切站拒重启局部接入；SiteManager 正常局点指针写入按数据根串行，归一化保留有效代次；首启使用同一指针锁；软回收失败只撤销本次仍可识别的最近局点写入，保留后续活动局点；其他维护回滚和坏库恢复仍未纳入；已接纳切站在渲染重载中退出，也会等待原后端退役。接管前中断仍待验证。`34cdd613` 拒绝退出后迟到的旧局点响应再启动切站；`820f789d` 移除退出等待超时的观察器，不转移仍存活的子进程所有权。已启动候选及提前落盘的局点指针仍独立待验 | 已有 Desktop 后端隔离切站、Windows 定向 45/45，不是 Electron 真机全进程 | 未验 | 单独数据目录、信任源、停止/取消/切站、资源和回退先完整验收；只按业务逐个评估默认 | 9a74d9efbdeb0b0237515d1db23aaad0ba5999a7；[C15 M02/M10/M19](C15-module-migration.md) |
| R2 | 历史时轴 PC-20 | PARTIAL | 旧归档/视窗/导出；D11 精确站/IP、UNKNOWN/GAP，有限丢包上下文有原文证据；Ground 历史与导出按等价的带偏移时间过滤，保持游标绑定（Linux TEST HTTP 与仓储验证）；`9884f42e` 在历史回放共享限额内保留绑定主备地址的已确认丢包，保持真实分母和原上限；`18bfb603` 只省去不适用路径的一次索引目录查询，不改结果或游标 | 未验全源/低配 | 未验 | 用同窗同 MR、不同目标做分母/零值/空窗/偏移/截断对账；不把邻近事件当因果 | [D11](D11-ground-archive-target-ping.md)、[D12](D12-ground-loss-bucket-event-context.md) |
| R2 | MR/MESH 与车辆质量 PC-21 | PARTIAL | 原始切换/MR/MESH 与独立主备；补录保库，明确偏移且无冲突才上轴，同批 AP 标签证据可定位；`40efb620` 的 MESH 切换报表和 XLSX 原文按真实来源隔离，缺少来源不推断；不是现场验证 | 未验工程时钟和原生界面 | 未验 | E 继续历史、回放和真实原文取证；车辆质量建模/评分暂停至有足够现场数据。按同站、同车、同会话、同快照和方向区间核对，未知不猜 | [G06](G06-archive-vehicle-link-scope.md)、[C15 M15～M18/M34](C15-module-migration.md) |
| R2 | 多机身份与安全续补 PC-22 / C | BLOCKED | G07-A 已有轻量包、身份冲突与受信回执保护；待人工核对的回传已在预检明确提示，结构暂停，仍可仅导入原始数据。双库及收尾证据齐全时只补记完成，不回写并发编辑；证据不齐或漂移仍暂停 | 原生界面既有 46/46；本轮中断恢复 Linux 7/7，Windows 字节兼容和架构通过；Windows 完整回传尚未验证 | 未验 | G07-A 基础回传与幂等/人工处理纳入 RC2；G07-B 高级自动补偿、整库/整站自动续接独立延后。按下文防放行门，不自动补写 | 4845f3c4c2154a604853b3aa2ebb79f85f7e6026；不开放自动补写 |
| R2 | 性能与代码治理 PC-23 | PARTIAL | F 已删除无有效调用的里程包装（−4 行），保留正式格式化及历史兼容；E24 是 120,000 事件、200 台 MR 的合成混合读写，未启默认。按 E03 同口径复测 392907de：1,296 文件、499,890 行，比 0a3253fe 增 487 行。Online MR 时间轴同一请求只查一次会话目录且避免混档；Linux 合成 4,393 个目录 P50 约 430→200 ms，37 次完整结果等价 | Online MR 查询与 API Windows 43/43；低配与现场性能未验 | 未验 | 固定同负载、等价结果，分冷热与读写权重，记录 P50/P95/P99、吞吐、CPU/RSS/磁盘。原 475,710 行，净增 24,180；目标 237,855，仍差 262,035。减半与 100× 不是首包门槛 | e591713c3155a101e7e791ac7cf701cb9256e5b0；[E24](E24-ground-event-index-mixed.md)、[E03](E03-product-code-governance.md) |
| R3 | Windows 制品、安装/升级/回滚 PC-30 | BLOCKED | Windows 构建准备与 RC1 并行；Full Installer 和 Portable 分开生成，现有包装不满足旧版安全共存 | 工具链已就绪；测试版制品、原生安装/卸载及 Portable 重定位未验；干净源码 Renderer、Main、Preload 已构建，锁定的官方 Windows x64 运行时归档 SHA-256 已验证；未完成隔离桌面启动及安装态验收 | 不适用 | 沿用旧 app ID/HKLM 指针及 Portable 用户配置查找，不可作为共存测试包。先隔离应用身份、两注册表视图、数据和 profile；普通启动与移动后各用合成旧版哨兵验不触碰，再固定同一 SHA 构建；包冒烟不代原生安装 | [构建规范](../../release/BUILD_AND_RELEASE.md)、[安装器数据根](../../../apps/desktop_electron/build/installer-data-root.nsh)、[Portable 数据根](../../../apps/desktop_electron/src/main/portable-data-root.ts) |
| R3 | Electron 与低配长稳 PC-31 | BLOCKED | 旧 GUI/Backend 生命周期；只具备隔离实机、模拟及包 smoke 的分项路线 | 未验证真实 4C/8GiB、2C/4GiB 和 8/24/72h | 未验 | 依赖 PC-30；测 A→B→A、故障重启、停机资源释放、CPU/RSS/Private Bytes/线程/句柄/磁盘；模拟/强制回收不代正常退出和原生长稳；桌面 TEST 不要求 Authenticode；仍需启动前独立 profile 与网络边界证明，并遵守操作系统和执行环境的强制限制 | [原架构 CH25/T19](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R3 | 真设备、局点长期验收 PC-32 | NOT_STARTED | 杭9/杭10 旧版验收只作历史参考，不代 V2 | 先过固定制品与真实低配 | 无本期新授权，不接现场 | 依赖 PC-30/31 和独立一致性证据；每个授权局点单独留证，故障恢复和长稳通过后才进入正式发布决策 | [杭9](../../release/HZ9_FIELD_COLLECTION_ACCEPTANCE.md)、[杭10](../../release/HZ10_FIELD_COLLECTION_ACCEPTANCE.md) |

## 依赖图、并发和进入条件

- 主链 PC-00/01 → PC-15 与 PC-10 → PC-11/12/14 → RC1；PC-13/20/22-A 并行准备 RC2。W 的 PC-30 隔离与构建准备立即并行，实际制品仍按 RC 门禁；无规划运行及 12 列证据不能替代现场验证。
- 历史链：PC-10/11/12 的 Raw → PC-20 历史；PC-21 仅原文证据及回放取证，车辆模型暂缓。PC-22 基础回传与高级自动续补分开，F 的 PC-23 同口径统计及经验证退役不等待整阶段。
- 分工：A 采集引擎/Syslog，B 轨旁，C 基础回传，D Quick Ping/Heartbeat/无人值守，E 历史及回放，F 按模块退役与精简，W 原生门禁和独立制品；主控保留集成和台账。分工不是实际并发计数，单文件仅一个责任人。
- 动态池通常维持 4～6 个有效执行单元，最多 2 组重型测试、1 个重构建；资源紧张降载，ROG 忙时暂停重测，性能测量独占。停留在基线失败的单项不阻断其他安全独立任务。
- 每轮更新实际状态和证据；代码切片经验证后只走 ROG 正常快进并独立回读完整 SHA。未推与候选明确分开。默认、生产和现场保持授权边界，不因平台基线失败放宽门禁。

**文档基线差异**：本台账的 34 个模块 ID、15 个产品任务 ID 和相对文件链接已对账。文档路径门禁与正式父提交均是 19 通过、3 失败；AOCI 和 Electron 测试夹具目录 README 后续已由 cc3bd301 补齐，两平台目录门禁各 9/9；旧路径审计不可视为全面 L4 通过。

## PC-22 恢复的所有权与放行门

**当前：BLOCKED，自动续补停用。** 这里描述验收要求，不是已实现的恢复命令，也不授予生产维护权限。以下三种恢复范围不能互相代替：

| 现有入口 | 隔离证据与所有者 | 尚不能据此放行 |
| --- | --- | --- |
| [任务结果库原地回滚](../../../scripts/maintenance/close_task_result_ref_only.py) | 同局点维护锁覆盖实际备份回滚；[回归](../../../tests/test_close_task_result_ref_only.py)核对原结果和回滚期间锁的连续性。检查点结束与连接初始化失败都会释放自有连接。证据：`a840136f`、`fe602402`、`4b1c00c5` | 不等于普通任务写入或整站替换纳入同一所有权；文件身份不变也不能证明库实例代次未变 |
| [正式库替换及回滚](../../../src/netconsole/services/production_database_maintenance.py) | 已受控的维护入口同时要求局点维护锁和运行时静止条件，并在替换后核验 | 仅覆盖该入口；没有证明 PC-22 会同步更新库代次，不将正式维护当作实验入口 |
| [整站包替换](../../../src/netconsole/services/site_storage.py) | 使用站点导入与包替换的独立所有权和日志 | 不把包导入成功或包租约当作任务库续补授权 |

验收顺序：

1. **写前记录：** 对已批准的操作，先记持久的待核对状态，绑定局点、库类型、操作、来源和目标，由独立于被恢复库的记录管理库代次。进入待核对即令旧代次失效；新旧计划都不得写入。
2. **独立核对：** 由指定的复核方确认恢复来源和目标、实际覆盖的写入入口、备份及预期结果。核对任务快照、事件、结果和相关删除证据；数据库完整或结果摘要相等不能替代这些检查。普通写入、未知文件置换或权限范围无法确认时，保留现有数据及证据，继续待核对。
3. **明确放行：** 仅当同代次、同操作的证据齐备，且独立进程验收证明核对到放行间所有相关入口受控，才允许记录新代次已核对；此前不开放自动续补。中断、核验失败或证据缺失，应在重启后仍可识别待核对，不能让旧计划重新有效。

退出条件：以隔离数据库分别完成原地回滚、整库替换和整站包替换的独立验证，覆盖合法普通写入、中断重启、旧计划拒绝、异常不覆盖数据；分别记录 Linux、原生 Windows 和完整 L4 结果。此前隔离试验未证明真实并发回滚可安全放行，不上调本项状态。

## Windows V2 正式测试版里程碑（2026-12-20）

以下阶段沿用现有 PC 编号和 34 模块；里程碑不作为接管等级证据。不以长稳试验代替功能验收，也不为开始构建而等待长稳结束。

| 阶段 | 验收边界和当前缺口 |
| --- | --- |
| RC0 接入准备 | 核对当前正式分支、已有候选、受信产品调用链及 Windows 工具链；同一整合 SHA 的 L4 结果要齐。已有锁定前端环境，A/W 待完整门禁。 |
| RC1 核心采集 | PC-10/11/12/15 进入真实 Electron：Syslog、Quick Ping、Heartbeat 与统一采集调用链；PC-14 可启动、停止、确认排空及归档，失败不冒充完成。达成后构建独立数据根的内部包。当前只有源码构建和已核验的官方归档；签名不再是内部测试门槛；隔离启动和新旧版本共存仍须验证。目前未完成桌面启动或测试安装包验收。 |
| RC2 完整业务 | PC-13 轨旁 AP 与设备、PC-20 MR/MESH 基础历史回放、PC-22 基础轻量包和多机回传（待核对/人工恢复）。已验收的对应旧入口仅在测试版屏蔽，不双跑、双写或隐式回退；其他必需业务继续在原索引验收。交付 Windows x64 Full Installer 和 Portable。 |
| RC3 现场候选 | 用同一制品验 PC-30/31：Windows 安装态、开发数据隔离、正常退出与资源释放、切站、多业务和故障恢复、回退；实际现场 PC-32 另行受控验收。 |

PC-21 车辆质量建模、PC-22 高级自动补偿、PC-23 全量 100× 优化和 G09 全仓减半目标均不阻塞首个完整测试版。人工待核对不授权自动续补，也不允许用旧快照覆盖现库。

F（G08/G09）与产品接管及 Windows 构建并行。已经证实被替换并完成必要回归的旧源码可按模块删除，不必等待所有模块或现场验收；必须确认无有效动态调用、打包或历史兼容职责，利用原 Git 历史恢复。保留历史格式读取、迁移、业务事实、原始数据、有界队列和事务证据。除 SSH 中转、SFTP 必要临时缓存外，缓存清理须同时核对查询次数、内存与响应，不把有效业务数据当缓存。

## 34 项接管索引

模块名称与旧版决策沿用 C15 原表；下表只更新可核进度和依赖。各行的 Windows／现场／提交与验收步骤以对应 PC 主任务列为准；主任务有隔离证据不自动升级该行。NOT_STARTED 指没有 V2 接管证据，不表示旧功能不存在。

| 模块 ID / 旧版功能 | C15 决策 | 产品阶段 / 任务 | 接管状态 | 可核证据边界 / 下一项 |
| --- | --- | --- | --- | --- |
| M01 设备管理与设备档案 | REUSE / P1 | R0 / PC-01 | PARTIAL | Static 和设备详情局部可读；设备档案列表、版本与历史回查逐项对账 |
| M02 设备采集／批量诊断 | REFACTOR / P0 | R1 / PC-15 | PARTIAL | 隔离批量诊断/LLDP 分支；验证一般批量响应先落 Raw 和失败重放 |
| M03 SSH/Telnet 终端 | REUSE / P1 | R1 / PC-15 | NOT_STARTED | 新接管未证，旧终端正常保留；验证直接/Relay 生命周期及退出释放 |
| M04 组织、线路拓扑 | REUSE / P0 | R0 / PC-01 | PARTIAL | 底座相邻；拓扑站/段/场按稳定身份与局点验证，不按名称合并 |
| M05 轨道基础资料、关系 | REFACTOR / P0 | R2 / PC-22 | PARTIAL | 轻量包与基础资料有隔离证据；三方升级及冲突保留不代生产 |
| M06 AP 布点与工程设计 | KEEP / P1 | R1 / PC-13 | NOT_STARTED | 旧布点功能保留；不动 AP 规划，等真实导入与区间/里程多解验证 |
| M07 AC 管理和 FIT-AP 资源 | REFACTOR / P0 | R1 / PC-13 | PARTIAL | AC 主表筛选/标签同一次分组，详情不把旧组当当前；FIT-AP 设备链路仍未闭合 |
| M08 AC MESH Link | REUSE / P1 | R2 / PC-21 | ISOLATED | AC Mesh-Link 手动与常驻 worker；等采集钟和设备钟及同刻冲突复核 |
| M09 轨旁 AP 业务与光衰 | REFACTOR / P0 | R1 / PC-13 | PARTIAL | 12 列、不依赖规划、定向发布与两站开发核对；真实默认仍未验 |
| M10 无人值守生命周期 | REFACTOR / P0 | R1 / PC-14 | PARTIAL | 受管 STOP 与归档分证据；全源、停机和冷恢复未闭环；已有持久记录完全吻合时，冷读保留具体 Syslog 归档失败原因 |
| M11 Quick Ping | REUSE / P0 | R1 / PC-11 | ISOLATED | Windows 旧链已验真实 fping；隔离回执已配对保存 Raw 与解析证据，待真实 Windows V2 接线及切站；写入失败的样本不发布成功状态，未验断电持久化 |
| M12 Heartbeat | REUSE / P0 | R1 / PC-12 | ISOLATED | 本机回环已接入隔离 Raw、确认及认证历史；尚非默认，待原件异常恢复及真实采集链路 |
| M13 Syslog | REFACTOR / P0 | R1 / PC-10 | ISOLATED | 现有 Windows TEST UDP 原件保全；正式要求 TCP 优先、UDP 可并行，原始日志与解析共用一条整数身份链。正式启动、归档及重启尚未验收 |
| M14 历史归档/回放 | REFACTOR / P0 | R2 / PC-20 | PARTIAL | 精确目标、缺口与事件上下文；已验认证 TEST 本地只读，仍未验正式 History V2 界面和导出；有界历史回放保留明确主备地址的确认丢包 |
| M15 车载 MR 在线/离线会话 | REFACTOR / P0 | R2 / PC-21 | PARTIAL | MR 原始响应、时间证据；真实会话重建和 Channelbusy 尚未收口 |
| M16 MR 原始 MESH 日志 | REUSE / P0 | R2 / PC-21 | ISOLATED | MESH repeat 片段与归档证据；持续采集及重建未接管 |
| M17 车辆主备映射与在线信息 | REUSE / P0 | R2 / PC-21 | PARTIAL | 主备隔离相邻证据；车辆跨源归属和历史对账未验 |
| M18 通信质量模型 | REFACTOR / P1 | R2 / PC-21 | PARTIAL | 现有物理 AP/RSSI 与证据范围；不等于车辆综合评价 |
| M19 任务中心、队列与结果 | REFACTOR / P0 | R1/R2 / PC-15/22 | PARTIAL | 已登记回执、终态与隔离 Tasks；完整生命周期与安全补偿未闭环；退出后拦截迟到切站和清理超时观察器，未证明已开始切站的可恢复性 |
| M20 多局点/导入导出 | REFACTOR / P0 | R1/R2 / PC-15/22 | PARTIAL | 隔离 A→B→A/轻量包差异；原包保护未达 L4、正式多机接力未验 |
| M21 配置采集/Netconfig | REUSE / P1 | R1 / PC-15 | NOT_STARTED | 旧 Netconfig 保留；下一步先画原始采集和归档调用链 |
| M22 文件管理、SFTP 与诊断导出 | REUSE / P1 | R1 / PC-15 | NOT_STARTED | 旧 SFTP/导出保留；规划独立传输限额、续传和原件保护 |
| M23 轨旁报表、Excel/WPS | REUSE / P1 | R1 / PC-13 | PARTIAL | 已生成/重开 XLSX 证明行契约；原生 Excel/WPS 仍待独立 |
| M24 网络工具、计算与扫描 | KEEP / P2 | R1 / PC-15 | NOT_STARTED | 旧网络工具保留；只读盘点 TEST 工具来源与实际接管门 |
| M25 本机流量工具 | KEEP / P2 | R1 / PC-15 | NOT_STARTED | 旧本机流量工具保留；无 V2 新接管证据 |
| M26 本地网络服务 | KEEP / P2 | R1 / PC-15 | NOT_STARTED | 旧本机网络服务保留；再看独立生命周期与资源边界 |
| M27 系统配置、版型与升级 | REUSE / P1 | R3 / PC-30 | NOT_STARTED | 旧版型升级保留；固定 V2 安装/回滚规则与真实装机窗口 |
| M28 运行维护与诊断 | REUSE / P1 | R3 / PC-31 | NOT_STARTED | 旧维护诊断保留；实际资源采样与故障报告按制品验证 |
| M29 库升级及回滚 | REFACTOR / P0 | R0/R3 / PC-01/30 | PARTIAL | 底座只读隔离证据；未证明正式数据库升级/回滚 |
| M30 命令参考与业务日志 | KEEP / P2 | R0 / PC-01 | NOT_STARTED | 旧命令参考和日志保留；只读标注不变接口 |
| M31 系统工具目录 | KEEP / P2 | R0/R3 / PC-01/30 | NOT_STARTED | 旧工具目录保留；验证平台工具及发行依赖 |
| M32 独立旧 Syslog 工作区 | DEPRECATE / P2 | R1 / PC-14 | PARTIAL | 旧 Syslog 深链继续跳转；不得默认重新建单独工作区 |
| M33 历史远端执行 Agent | DEPRECATE / P2 | R0 / PC-01 | PASS_WITH_EVIDENCE_CAVEATS | 仅本地能力的既有禁用边界，不能据此新增远端运行 |
| M34 完整跨源通信质量模型（V2 新目标） | REFACTOR / P1 | R2 / PC-21 | BLOCKED | 未有跨源车辆质量端到端；先补稳定车辆、AP、区间、时标与血缘 |

## 2026-12-22 15:34 实际产品接管增量（沿用 C15 的 M01–M34）

用户体验确认：成熟主框架已恢复，但内嵌临时验证面板不算正式接管。直接改造原有成熟 Vue 业务布局、组件与独立路由；设备管理不得承担 Syslog、Heartbeat、轨旁 AP、无人值守等业务。内部整数 ID、Host 授权、凭证、时间区间及关联自动处理；不恢复 UUID、旧 DB、旧历史、旧包或双写。成熟业务完整接管后才退役临时验证页和无有效调用的旧实现。以下只更新当前相关模块，其他 C15 状态保持，不重作全量审计。正式证据基线 `2fa98a8d523eeb4f84bc191fd2c0ec8bec4da4fd`（Windows 102 后端、156 前端、Node 38 通过/6 平台跳过、两端类型及 A12 12/12）；Windows 产品窗口候选 `3c5ed612143f9b5e9c048dab4bea2591309c6188` 仅独立合成环境，已构建便携版及安装版并操作原 AC、轨旁、回放和无线历史页，未执行真实采集、安装卸载或实际 CRUD。候选与正式交付分别记录。六维证据独立，不能将底层或原生测试换算为 L4。

| C15 模块 / 原成熟页面 | 底层架构 | 原生后端 | 正式接线 | 成熟 UI | 实际用户闭环 | 性能/稳定性及下一缺口 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M01 设备管理 `DeviceManagementView.vue`、`DeviceGroupPanel.vue` | 整数 Static 已实现 | 受信独立 writer 原生读写、稳定身份和异常停写已验证 | 原设备管理路由接成熟 `DeviceManagementInventory`（PARTIAL） | 原布局、分页、批量选择、明细和实际持久化读回；未批准禁写 | 受管 Windows child 的合成 CRUD 通过；真实产品窗口完整增删改查仍未验 | 5000 台合成设备 Static 大文件验证通过；已使用地址不得原地重标历史，现场/长稳未验 |
| M04 组织结构/线路基础 `DeviceGroupPanel.vue` 与原 rail 业务工作区 | Static 整数组织 | 受信原生组织新增、改名及父级调整，拒绝环及冲突 | 2fa98 原成熟组织路由/编辑接线 | 真实组织树、设备归属、写后原生读回 | Windows 受管测试通过，真实产品编辑、切站和重启尚待 L4 | 杭9/杭10实际组织规模和用户操作、资源释放待验 |
| M11 Quick Ping `QuickPingPage.vue` | Tasks/Raw/History 整数基础 | 原生 fping loopback/Raw/Facts 和历史已验证 | 成熟 `GroundUnattendedEntry` 路由已接线（L3） | 设备地址、配置、实际历史时窗及图表，分项验证停止排空 | 已有真实窗口候选但未执行授权采集；真实成熟页面启动/停止/重开仍待 L4 | 同语义采集 P50/P95/CPU/RSS 与停机释放待验；禁止显示内部技术 ID |
| M12 Heartbeat `HeartbeatPage.vue`、`HeartbeatSettings.vue` | 整数 Raw/Facts/History | 有独立采集与受信历史证据 | 正式 `/rail-transit/ground-unattended` 路由在 V2 Product 模式进入 `GroundNativeEntry`，挂载原成熟页的 native-only 路径；Renderer 产品集成测试覆盖路由、启停和停止后事实读取 | 原页与 native API 已接入正式 Renderer 调用链，测试使用受控运行时响应 | Windows 正式运行、真实数据授权启停和重读仍未验收 L4 | 批写、有界并发、低配长稳待验 |
| M13 Syslog `SyslogPage.vue`、`GroundSyslogDetail.vue` | 整数 Raw/Facts 与 TCP/UDP 共享任务 | Win 同口回环、持久事实链已具证据 | 正式 `/rail-transit/ground-unattended` 路由在 V2 Product 模式进入 `GroundNativeEntry`，挂载原成熟页的 native-only 路径；Renderer 产品集成测试覆盖双协议启停、状态核验与路由切换 | 原页配置/控制及 History 回放已接入正式 Renderer 调用链，测试使用受控运行时响应 | Windows 正式启动、真实双协议运行、排空和冷重启读取仍未验收 L4 | 队列、背压、丢弃统计、真实磁盘/RSS及长稳待验 |
| M09 轨旁 AP `TracksideApBusinessView.vue` | 整数 Static/动态事实 | 原生准确 LLDP 当前身份映射、光衰分页除旧代次 | 2fa98 原成熟路由已接线 | 12列、真实主备/AC关联、当前页事实筛选，未知不推断在线 | 3c5ed 实际产品窗口进入原页；未经现场真实采集或正式 Excel 导出 | 实验 1200 AP 全分页 P50 143ms、4800 AP 1.17s（Linux 仓储，不是现场/整链）；跨页筛选、Excel独立授权与长稳待验 |
| M10 无人值守 `GroundUnattendedView.vue`、`GroundUnattendedReplayView.vue` | 原生 Tasks/预算/History | QuickPing/HB/Syslog 分项已有；2fa98 真实独立历史查询、精确时域导航 | 原成熟回放及 Quick Ping 接线；其余真实 native-only 入口候选 | 回放原工作区、实际当前页日志与事件查询及时间钻取，不虚构连续状态 | 3c5ed 实际成熟回放窗口；完整多源启动、停止、排空、归档和重读未验 L4 | 多源同任务、资源释放、真实长稳待验 |
| M19 任务中心（原 JobCenterView 工作区） | Tasks 整数 | 当前事实/任务读取及授权停止 | 正式 `/tasks` 路由接入 `JobCenterView`；V2 Product 分支读取 native Tasks/History，并提供 aggregate、单 Heartbeat、Syslog 和 finite task 的精确停止入口 | 原任务中心和运维概览已接入 V2 Product 调用链；Renderer 产品集成测试覆盖证据展示、Raw 回放和授权停止 | Renderer 合成运行时验证通过；Windows 正式运行下完整用户任务生命周期仍待 L4 验收 | 状态事件、限频、有界队列与退出释放待验 |
| M20 多局点与整站 Data（原文件/局点菜单） | 四库及复制持久性机制 | 2fa98 独立授权副本读者、正常关闭/取消/排空、回原局点须精确原物理身份 | 原生菜单已接线，独立合成进程 A→副本B→原A 证据 | 复用原主框架、拒绝错根/同ID冒充/拒绝授权 | 真实 Windows Electron 用户打开/关闭及返回原局点未验 L4 | 大站复制耗时、无覆盖、资源和安装后读取待验；复杂多机同步延期 |

当前 ROG 固定三路（R1/R2 Luna xhigh、R3 Luna high），2026-12-22 17:20 三路均因账号使用额度退出，客户端提示 18:36 后再次尝试；不降级、不启动第四路。云端独立开发及普通 Windows 验证继续，原提交与未提交代码均已保全。以上均未将 L4、现场、RC1 上调。后续按业务原页和实际运行证据滚动更新本节，而非不断新增台账。
