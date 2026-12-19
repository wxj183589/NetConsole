# NetConsole V2 原始架构符合性矩阵

**用途**：这是可滚动复核的产品差距表，不是交付通过证书。每行原文编号/标题均保留；任务名 A–F、D09 等不能替代原设计。证据快照：产品基线 `997037d2`、8.6 冻结 `b8ae8de9`、B `c2f3e023`、C `6702ed01`、D09 `b0be7185`、D10 验证快照 `589c424f`。首版资源停止/取消/并发优先级回归已更正；同一代码树 74 后端、12 Vue、门禁 12/12，集成分支另复测 17 后端。

## G05 滚动更新（2026-12-18）

- G05-B 轨旁 AP 无布点设计已解除实际业务生成和站点统计对 AP 规划的强制依赖；精确 LLDP/交换机身份仍是实际归属证据，规划缺失作为可见异常保留。产品提交 `457fcbed`。
- G05-B Vue 主表和主业务 Excel 已统一为规范 12 字段及顺序：站点、车站交换机、交换机厂商、接口、链路、AP MAC、AP名称、交换机侧收光光衰、交换机侧光衰状态、AP侧收光光衰、AP侧光衰状态、业务更新时间。产品提交 `d0177da0`、`b04d99fd`。
- 定向证据：轨旁 AP 相关 Python `122 passed`、AC 管理导出 `6 passed`、Renderer `109 passed`；未将这些定向结果升级为 Windows/现场或 G05-A 正式统一采集接管。
- G05-A 当前仍为 `V2_ISOLATED`：Electron Desktop 未注入正式 V2 wiring；V2 Raw/Shadow 组件仍要求明确隔离 TEST 根，旧 Ground supervisor 仍承担默认采集。下一步必须先完成产品数据目录、迁移、Raw 持久化和协议端口装配，再进行默认切换。

- G05-A / 正式入口切片（2026-12-19）：修正 Electron Backend 的 Ground 回放模式热切站状态。真实 `electron_runtime.build_app` → 已鉴权局点激活 → Ground 站点装配 → `/api/health`；修复前初次启动正常，但 A→B 切换后 `playback_only` 同时误报未就绪。修复后 A→B→A 都保持回放就绪，测试禁止实际启动 Ground/Heartbeat 采集器。生产修改限 `backend/api/main.py`（净增 1 行）；没有启用 V2 默认采集、改变存储或测出性能提升。
- 接力：`PYTHONPATH=src python -m pytest tests/test_site_storage_api.py::test_desktop_playback_remains_ready_across_site_rebind -q`。架构门禁 12/12；新目标通过。Electron 后端扩跑 42 通过、1 跳过，8 项 Windows iperf3 限制在未修改基线上同样失败。Linux 合成 TEST 根，仅替代此平台不可用的 iperf3 定位；普通 Desktop 的相邻切站/重启测试在 Linux 未经替代时仍被 Windows 工具平台限制。Windows/Electron 全进程和现场均未验。下一切片：核对正式 Ground 的站点切换是否先停旧采集、再启动新站点，补故障和回滚用例；不得因回放修复宣称 V2 正式接管。

- G05-A / 采集交接切片（2026-12-19）：正式 Electron 后端的站点激活，先停旧站 Quick Ping、Heartbeat、Ground 并确认旧站 Ground 排空，才装配/启动目标站；后台延迟启动与 Ground 交接使用同一把锁。目标启动失败且已停稳时，由原局点回滚路径重新装配原站，不复用已关闭的 executor；旧或新站无法确认停稳时，不启动另一组采集，Ground 返回 503，切站错误不再声称已恢复。未启动的候选对象释放时不写入已有运行的后台退出检查点。生产修改净增 80 行（未测性能收益），未切换默认 V2。
- 证据：真实 Desktop 启动与 HTTP 激活接到隔离 TEST 数据；采集生命周期用本地替身，原代码四种场景均出现双站启动顺序，改后覆盖正常交接、旧站停不下、目标部分启动失败后重建旧站、目标也停不下时禁止重试启动，以及回放、Raw 排空/检查点回归，共 22 项通过。既有 Electron 扩跑有与基线相同的 Linux 缺 Windows iperf3 限制；无现场、Windows 全进程或真实压力验收。下一步：覆盖启动等候期间的写入请求以及回滚重建也失败的正式行为；再验证实际受管 Raw 采集的停机完成证据。

- G05-A / 并发和恢复诊断（2026-12-19）：在局点运行时开始重绑时即阻断新的 Ground 读写，不再等其他服务全部重绑后才阻断；交接中的健康接口显示未就绪。合成 Desktop HTTP 在局点指针已变更、Ground 仍绑定旧站时，基线两种启动时序均返回旧站状态，现返回 503 且新写入不落旧站；后台延迟启动与切站交叉时仍先停旧采集。原站重建也失败时，健康和状态接口使用专属错误，不把活跃局点指针已回滚误报为采集恢复。生产代码净增 18 行，无性能提升或 V2 默认接管结论；只覆盖上述运行时阶段中新到的请求，不宣称取消已进入的请求、处置实际 Windows 或现场负载。下一步验证实际受管 Raw 队列的排空和停机完成证据。

- G05-A / 受管 Raw 封段失败与终态回读（2026-12-19）：在现有 Ground 产品 HTTP 的隔离 TEST 装配，发出停止时保留尚在确认的原始写入。以封段发布前失败、发布后返回异常两种故障注入验证：任务都以 `FAILED / SEAL_FAILED` 结束，不生成导出包；1 条已确认原文与回执摘要仍可独立核验。发布后可另行核验封段，不追改已登记的失败终态。正常取消仍为 `CANCELLED / SEALED_PARTIAL`，不冒称完整。以重新装配的只读终态 HTTP 回读全量响应，结果相同且不改账本。
- 执行模式面板的只读终态现显示已登记的封段及导出结果；明确这次查询不重新核验原始文件，不把计数当实时储存保证。生产代码仅 Vue 净增 18 行；定向产品 HTTP 3 项、Renderer 25 项、应用 TypeScript 与架构门禁 12/12 通过，不改采集、持久化、Windows、现场或默认路径。下一切片核验真实已登记的源适配器对终态和原文的证据是否一致，不把合成源当正式采集接管。

- G05-A / 已接收源与受管停机（2026-12-19）：隔离 Ground 产品 HTTP 接入真实 UDP Syslog 回环 receiver，修复了已在入口持久化的观测被引擎重新生成本机时钟、导致原回执虽存在但不能按同一观测确认的问题。受信源可交付精确的 `Received`；引擎严格验证流键、序号、选择器及尝试号和字节上限，保留原入口时间，仍以同一对象回读校验，不凭相同文本认定已确认。
- 受管单源可登记有界排空回调；确认了站内 Raw 不等于已停止来源。停止期间 HTTP 保持 `STOP_REQUESTED`，先排空，再决定封段。排空未获确认时保留已核验原文，记失败、不封段、不导出，并在当前运行时阻断下一次采集，不暴露异常细节。测试真实回环仅送 1 条合成字节，分别覆盖正常取消/部分封存与排空不确定；原无停止、第二条写失败、合成 Quick Ping 进程及引擎观测校验一并回归。不接现场，不变默认 Electron 采集，不声称跨源或真实 Windows 验证。后端 43 项、前端 26 项、应用 TypeScript 与架构门禁 12/12 通过。生产代码净增 46 行，无实测性能结论。下一步：验证已登记 Quick Ping 的进程退出和两类回执在同一受管终态可对账。

- G05-A / Quick Ping 排空与子进程退出（2026-12-19）：后台停止采集时不把已有原始回执当作 fping 已退出。只在子进程退出经确认后注销进程并释放对应 IP；退出不确定时目标和任务保持失败，超时标志不覆盖失败，原文和回执计数仍保留。局点关闭先通知各任务停止，在共享时限内等待排空；若线程或子进程退出无法确认则抛出失败，Desktop 切站不启动另一组采集。已关闭的 Quick Ping 实例不再接受新任务。
- 验证：真实 Quick Ping worker 使用合成 fping 子进程，比较停止成功、停止失败、到达时限还未退出及回执写入尚未结束；确认失败不注销进程、不释放同 IP，原始字节与摘要相符。真实 Desktop HTTP 验证旧站 Quick Ping 不停稳时不启新站。75 项相关回归和 9 项 Desktop 定向通过，架构门禁 12/12；另 4 项打包工具探测因 Linux 不支持 Windows 工具目录，两版同样失败，1 项跳过。生产净增 45 行，无性能结果、无现场或 Windows 实机验收，不切 V2 默认。下一切片：重新盘点普通 Desktop 的正式 G05-A 运行时开关与 Raw 接管设定，避免继续仅增加隔离验证。


- G05-A / Desktop 启动拒绝不支持的 V2 仓库装配（2026-12-19）：Electron 的 isolated_test 存储模式不会改变 Python 后端固定的 DESKTOP 业务装配。曾经误带隔离仓库配置会先进入路径解析、存储预处理和实例锁，再在建应用时被拒绝。现以共享配置判定在实际 Electron 后端 CLI 的路径解析之前拒绝，单独指定根、站点或空的配置类型均不触碰数据根或监听端口；正常启动和既有隔离 TEST 装配契约未变。3 个红测转绿，真实 Python 子进程验证退出码 3、仅有结构化启动错误且无数据目录创建；扩跑 52 通过、1 跳过，8 项 Linux 打包工具失败与未改基线一致；架构门禁 12/12，生产净增 15 行。未运行原生 Electron/Windows，不切默认、不访问现场。下一步：对正式入口验证受管 V2 的独立数据根和可信源装配，不把隔离变量当成运行模式开关。


- G05-B / 双向光衰时间窗口（2026-12-19）：轨旁 AP 实际业务行使用精确采样时间差判定。刚好 30 分钟仍可计算，超出 1 微秒也不输出双向 dB 并记为样本过期；返回的整数秒、两端采样时间、业务更新时间及 12 列导出契约不变。用真实 HTTP 和隔离 SQLite 验证 5 组边界/缺测，在轨旁 Web、ZTE、导出组合中 119 项通过；无规划旧断言及 Linux 无 Windows iperf3 各 1 项在原基线亦失败。生产净增 1 行，不含新查询、Windows 或现场验收。下一步验证无规划站/场/库和首次发现的可信 LLDP 身份。


- G05-A / 隔离仓库禁止旧采集手动入口（2026-12-19）：当受信 V2 仓库已显式装配时，Ground 手动入口与能力声明遵循后端装配的旧采集禁用决定，不再只依赖进程环境。真实隔离产品 HTTP 在未声明采集模式时，旧客户端启动、显式 STANDARD、Quick Ping 和 ARP refresh 均拒绝旧采集；普通 Desktop 与受管隔离 STANDARD 的门禁未改变。35 项定向通过、生产净增 9 行；不是正式默认接管、Windows 或现场验收。下一步验证显式的启动能力装配。



- G05-B / 当前邻居身份优先（2026-12-19）：轨旁实际 HTTP 行若已看到当前 LLDP 新 AP，则无论是否已入 FIT-AP 清单，都不借旧 AP 的名称、UUID 或光功率。只有完全没有当前 LLDP 时仍保留标为旧的历史证据。三态真实路由+隔离 SQLite，110 项相关验证通过（排除 1 个已确认过时的无规划断言）；12 列/API/查询规模不变，生产净增 3 行。暂未覆盖精确端口回退与当前观测冲突，下一项核对该边界。不含现场或 Windows。


- G05-B / 精确端口回退的身份冲突保护（2026-12-19）：交换机 MAC 与端口相符不足以覆盖当前 AP 观测；候选 DOM 或 AC 登记的 AP MAC 与观测明确不同，或现有身份本身有歧义时，不自动匹配或借用光功率。合法的候选缺 MAC 及同交换机其它端口场景保持。真实轨旁 HTTP/隔离 SQLite 五态红绿，143 项既有及新增回归通过（排除 1 个已在基线复现的旧无规划断言）。生产净增 12 行，无新增查询；未验 Windows、现场或正式默认采集。下一项验证实际首次光衰失败/重试的 Raw 和回执一致性。


- G05-A / 正式后端可执行的只读开发装配（2026-12-19）：相同 Electron Python CLI 新增显式非打包开发入口，要求独立同次 TEST 根、新空 active、现有隔离 V2 仓库、所有者目录权限和关闭旧采集/生产写。走真实进程和本机回环，正确会话只可读健康与固定局点仓库元数据；无合格会话、错局点、非 GET、采集路由和文档均不可用。不建存储清单、不接正式业务服务，原库摘要和空 active 保持。19 项 CLI 与旧启动定向回归通过，生产净增 76 行。只在 POSIX 开发输入下验证，不是 Electron GUI、受管离线运行、可信源登记或 V2 默认接管；下一步验证可信终态登记，不打开其它 API 或生产目录。

- G05-B / H3C 光衰采样与实际写入分离（2026-12-19）：DOM 响应的原文回执与业务投影保留同一接收观察时间，写库另记业务更新时间；缺接收时刻不伪造。真实已登记任务首轮后续 LLDP 失败，DOM 原文及失败回执保留但不发布；独立重试不改旧回执，HTTP 采样时间精确等于新原文回执。23 项适配、实际首写与停机并发回归，生产净增 14 行。ZTE、默认 Raw 设置、12 列和查询规模不变；未验 Windows/现场。下一项纠正无正式规划时 UI 隐藏可靠实际在线数。

- G05-A / 受信写端登记终态的实际后端只读入口（2026-12-19）：隔离开发库后端可从私有启动握手接一条由现有写端封存的终态；读端只访问固定的同次兄弟账本，核对会话、authority、局点、模式、运行号、文件身份与全摘要。活动写端、错误/过期 pin、非开发或暖切均不接收，运行后账本变化返回 503，不自修复、不启采集或账本 writer。实际 pipe/loopback 读取 owner-read-only 账本与写端结果相同，33 项回归，生产净增 73 行。信任仍限于 POSIX 同 UID 私有启动环境，不是 GUI、Windows、现场或默认接管。下一项验证安全的启动方登记与只读证据接力。

- G05-B / 无正式规划仍显示可信实际在线（2026-12-19）：轨旁主条使用 FIT-AP 总在线，站点弹窗/表尾使用实际归属在线，二者不混用；资料不可用仍降级，规划数、计划离线和上线率仍不伪造。真实 HTTP 清空规划后，车站、同名车辆段与停车场业务仍在；空场不造行，物理离线不冒充计划缺口。无新增 I/O，不改 12 列或采集。后端 140、Vue 77、应用 TypeScript 通过，修复不再需要排除旧无规划断言。生产净增 6 行；非原生 Windows 或现场验收。下一项核查无规划实际导出与业务范围的一致性。

- G05-A / 独立终态核对子进程（2026-12-19）：仅受信 POSIX 开发启动方可显式创建只读 sidecar。写端确认关闭后才启用固定 Python 后端入口，独立随机会话，终态登记信息只走私有 stdin，不入环境或命令行；不会自动启动、替换主后端、暴露渲染器 IPC 或开启生产写。Electron 主进程管理器用替身子进程与真实本机健康探针验证参数、顺序、取消和主链不变；33 项与 TypeScript 通过，7 项 Windows 路径只在 Linux 上与原基线同样失败。生产净增 112 行。与上一切片真实 Python 后端验证分别成立，尚未将两者作为原生 Electron 场景跑通。下一项用受限开发启动器串联可信写端和真实只读子进程。

- G05-B / XLSX 不把缺规划当成零（2026-12-19）：真实 HTTP→导出 Worker→下载验证，同名车站/车辆段与停车场分别维持业务；无规划的明细与全量/筛选合计，对计划数与计划离线用缺失标记，保留实际在线；正式规划零及混合范围原合计口径不变。主表 12 列，Excel +08 业务更新时间与 HTTP 同源，不取采样或导出时钟。扩展 196 项通过，2 个原基线旧断言同失败、1 个 Linux 工具限制排除。生产净增 12 行，未验原生 Excel/WPS、Windows 与现场。

- G05-A / 写端到只读子进程的实际接力验收（2026-12-19）：真实 Node 管理器等合成 Python 采集写端持久化并回读 1 条原文、签出终态、退出后，才启动真实 Python 后端。实际回环读取与写端登记精确一致；无认证 401、采集不可用、关停后监听消失，原账本、仓库摘要与空 active 不变。组合 34 项通过，只加开发验收、生产代码净增 0；尚未接原生 Electron/Renderer、Windows、现场或默认采集。

- G05-B / 错误规划引用与可信实际归属分开（2026-12-19）：现场 AP 仍按可信 LLDP 和有效稳定站 ID 正常关联、计入实际在线；同名遗留计划缺 ID 或引用无效时，只在该站没有有效正式规划时通过现有规划 WARNING 报告，不猜哪一个同名站、不把有效别站计划报错。统计分母、未匹配数、DTO 与 12 列不变。真实 HTTP 四场景含普通无计划/缺 ID/错 ID/有效同名另站，相关 184 项通过；无现场或原生 Windows 验证。

- G05-A / 受守护 Syslog 回环绑定（2026-12-19）：仅显式隔离 UDP COLLECT_ONLY 返回该次真实监听及局点/会话/代次的只读登记，重复同一运行不换代；回环来源身份与实际写 Raw 共用唯一构造。正式 Ground HTTP 与真实 UDP 回环不再访问接收器私有字段，保留 Raw 失败、正常排空和排空不确定时的证据语义。27 个不同回归通过，生产净增 35 行。未把 live 捕获装配进 Electron CLI、未切默认、未验 Windows/现场；下一项接独立开发入口及受管启动与排空。

## G07 多机协作滚动更新（2026-12-19）

- 同一规范 FIT-AP 序列由主从机分配不同 UUID 时，新增身份的回传预检显示不可由逐字段裁决消解；Worker 在备份及更新前复核并拒绝结构导入，界面保留显式仅原文。真实 Desktop HTTP 与独立 Worker 验证冲突、拒绝伪造裁决、主/从及旁站保持、原文保真和重复导入幂等。异设备仅同名/IP/本地整数 ID 不会被误并。后端 18 项、Renderer 42 项及应用 TypeScript 通过。尚未处理已有 UUID 更新序列的碰撞、权威跨机稳定 ID 映射或 Windows/现场。下一项验证已有身份变更时的真实冲突和明确保留本地值。


- 已有 UUID 的自动序列更改：目标规范序列仍由另一 UUID 确定占用时，HTTP 预检给出不可逐值裁决的身份冲突，Worker 拒绝结构、保留仅原文与重放幂等。SQLite 派生序列键不再作为独立三方字段参与裁决；不冲突的单方改动、大小写更新和保留本地序列仍可用。涉及手工选择后才碰撞、交换序列或每 AC 资源跨表联动仍未处理；不自动映射设备。定向覆盖 23 个不同后端用例，生产净增 27 行。

- G07 / 手工裁决序列冲突（2026-12-19）：从真实 HTTP 到独立 Worker 验证，选择回传或手填序列若实际将占另一 UUID 的规范序列，则按普通动作→裁决的实际顺序在备份/写文件前明确拒绝，并在 SQLite 写事务内复核；选择本地、只导原文和前序已经释放的合法选择保持。站点、原文、回传包与库摘要核对不变。25 项后端回归，生产净增 68 行；未覆盖跨进程采集/回滚竞态、联动交换、其他表、Windows 或现场。下一项先核对回传故障回滚的锁权威。

- G07 / 仅原文回传失败后的恢复边界（2026-12-19）：新版已验证 Raw-only 日志禁止普通文件进入局点数据库域；恢复只撤销本次回传文件和站点元数据，不替换设备/任务数据库、不移除 WAL/SHM。真实回传注入失败和启动恢复验证外部连接已提交的数据保留，本次文件撤销；旧日志与普通结构回传保持原恢复分支，缺失或非布尔的新模式标记拒绝处理。33 项合成回归及收紧后的 8 项定向复验，生产净增 43 行。仅修复 Raw-only，结构回传快照阶段的跨进程写入竞态未解决，未测 Windows/现场。

- G07 / POSIX 结构回传的文件阶段恢复（2026-12-19）：在可能写数据库前先持久登记阶段；只有更新写入意图及目录同步成功才进入数据库。本阶段失败或冷恢复仅撤销已登记回传文件，不覆盖外部提交的库、WAL/SHM 或站点元数据；真正目录同步失败时实证没有调用数据库写入，重启遇到 APPLYING 仍保守。v1/v2 与 Windows 不启用新阶段；进入数据库后的跨进程竞态、外部同路径文件竞争和真实掉电均未闭合。独立回归 37 项与最后 12 项定向，生产净增 45 行。

- G07 / 从机新发现 AP 的单条 LLDP 历史连同回传（2026-12-19）：仅经独立校验并固定发行/包的结构回传，在单个新发现 AP、单 AC/唯一变更行、成功采集轮次、观察状态与到达原文证据完整、目标事务核对无已有历史等条件下接纳产品实际读取的 LLDP 历史。真实采集和独立 Worker 验证按物理 UUID 回读与从机一致（本地自增 ID 不比较），同名同 IP 另一 AP 不混入，原包或新包相同证据不重复。超出一条、普通未固定回传仍不支持；不修改当前状态、光衰、旧历史或自动映射。38 个案曾分两次通过，未验真实多机/Windows/现场。

## G08 滚动更新（2026-12-18）

- 公共表格文本测量缓存已完成一个有界治理切片：保留 `NcDataTable` 的重复测量复用，改为 512 项 LRU，命中项提升为最近使用，超限淘汰最旧派生测量值。产品提交 `2b46bb5c`。
- 定向证据：文本测量 `3 passed`；公共表格组件 `10 files / 70 passed`；未改变业务事实、历史数据或持久化存储。
- G08 总体仍为 `PARTIAL`：MESH、MR、任务、健康、终端、设备身份、业务快照及 SSH 信任等缓存/容器需按实际调用链继续核查，不能由本切片升级为全量退役结论。

## 原始依据与范围

- 主本为完整导出《NetConsole-V2-总体架构与详细设计规范.md》，73,635 字节，2,478 行，SHA-256 `2b16a4002d0d733c61d6d67f28f7dab202c53a091191a77259d7869e3423398f`。文中 L 为该文件的行号。顶层同名 MD 66,949 字节、2,330 行，SHA-256 `433867ad81941b26ce55873ff535f4fc7076bdd0bb866808a31f3d327e08307e`；章节与 A/T 表相同，但不是相同文件，完整导出版另有原图索引。
- R 原始表实际在完整可视化 HTML 第 46 图，MD 仅有入口；从 HTML 提取，并和原始页 HTML 对照。该完整 HTML SHA-256 `56ab61e1bba8ff9d69842cea2063f256ae69b7d0e653b547b27a83fc5fd9c246`，原始 MHTML SHA-256 `097d362dfbe92c3277988fe413fa7bf0f20ba5ce802486798c1876b6595c8d10`。
- M 行依 [C15 权威迁移台账](C15-module-migration.md)；V2-A 原始 `NetConsole-V2-Module-Mapping.xlsx`「模块迁移」第 6–39 行，实测 SHA-256 `3da49822ca05e0a2f64dc2e1fb107519eedd6eea49932c7dc7fa9a2231b633f3`。源文档保持原样，本文不复制现场资料、原始包或用户工程信息。
- **PARTIAL** = 有限路径/隔离测试有证据，未覆盖整项；**UNVERIFIED** = 对该条原要求没有可核验的完整或直接实现，列出的相邻资料只帮助下一步；**LOCAL_REQUIRED** = 有可定义的本地验收，云端不可替代。模块迁移意图并非授权默认切换。此处不计算“完成百分比”。

## 证据索引：产品入口 → 实现／验证边界

下表代号用于下文逐行定位。具体提交、测试文件和旧入口替换条件见链接。相邻证据不能升级该行状态。

|代号|真实调用、提交、已留证据|边界|
|---|---|---|
|A|V2-A 架构审计、性能基线、风险登记、迁移清单及其 XLSX；[C15](C15-module-migration.md) 引用原表和调用路径。|审计完成不等于新架构已交付。|
|B|[契约](B01-data-contract.md)、[批次日志](B04-recoverable-batch-journal.md)、[状态语义](B11-history-state.md)、[历史映射](B12-legacy-observation-mapping.md)；隔离 create_app → v2_product_repository_router → ProductRepositoryReader，见 C15/C00 和 `tests/test_v2_product_repository_api.py`。|影子库、只读或合成验证；不复用正式库。|
|C|[C01](C01-collection-engine.md)、[C03](C03-isolated-standard.md)、[C11](C11-projection-dispatch.md)、[C15](C15-module-migration.md) 中 C02/C04–10 的真实应用/worker→适配器及测试；`6702ed01` 为隔离 C 收口。|生产默认仍走兼容装配；采到解码文本不等于传输字节。|
|L|Ground 现有 POST start → `application/rail_transit/v2_ground_wiring.py` / `v2_multi_source_capture.py` → FileReceiptSink → GET execution-runs；[D09 回执](D09-ground-capture-attestation.md) 与 [D10 重启](D10-ground-restart-admission.md)。`tests/test_v2c_product_ground_wiring.py`、`tests/test_v2d_ground_restart_generation.py`；D09 主线 14 项和门禁 12/12，D10 增量覆盖真实进程退出、旧代次拒绝及新代次成功。|隔离采集，模拟输入，实际进程与文件；D10 陈旧封段不能认领；未断电验收。|
|Q|[C12](C12-resource-pressure.md)：资源探针→引擎准入/限载，`tests/test_v2_collection_resource_probe.py`。|合成压力，不是低配长稳。|
|S|现有设备概览 GET → device_detail_query_service → 已登记 Static 同快照名称/位置 → Vue 详情；[D02](D02-device-overview-static-candidate.md)／[D08](D08-device-overview-location.md)，`5bc219d4`、`tests/test_v2d_device_overview_static.py`。|仅明确启用；不是整站设备管理已迁移。|
|F|目标 FIT-AP 历史既有 HTTP → `services/ac/query_service.py`；`0b139400`，`tests/test_v2d_fit_ap_history_recovered.py`。另见 [C09](C09-fit-ap-direct-capture.md) 直连原文及 [年龄候选](E-trackside-request-age-restored.md)。|单 AP / 已注入的获取路径；不能代表全线光衰、车辆段、Excel/WPS。|
|H|Ground 现有历史路由 → 单条已投影 Syslog → [回放页](D06-ground-pinned-syslog-history-ui.md)；[终态回读](D07-ground-terminal-readout.md)。`03487c11`、`26b404b3`、`70cbf11e`、`1a7c3619`。|绑定已知 TEST 局点、代次或终态，非完整跨源工作台。|
|X|[迁移预览](B09-migration-preview.md)、[基础资料交换](B10-foundation-preview.md)、[本地封段传输](C14-native-sealed-transfer.md) 与 [冻结 Bundle 兼容](C14-frozen-bundle-compatibility.md)。|原生归档、旧格式和主从全产品交换分别判定。|
|E|[E02](E02-ground-archive-http.md) 真实 ASGI 路由 → GroundArchiveHistoryV2Service → 只读合成 SQLite → 完整 HTTP 正文；`84d72c16` 记录基线，候选 `b272f800` 未设默认。|24h/72h 未命中 P50 局部下降约 38%/55%；尾延迟、RSS 并非一致改善；[E05](E05-switch-optical-window.md) 仅确认交换机接口光衰计数指令约减 69%，候选未改默认，不能外推全接口或 AP 侧。 [E06](E06-syslog-ingest-profile.md) C06 隔离持久化实测主要时间落在真实 fsync；未削弱持久性或宣称现场吞吐。 [E07](E07-sealed-export-cost.md) 原始响应单遍校验与独立整包复验已验证；仅隔离 TEST 导出，不改变生产默认。 [E08](E08-trackside-snapshot-retention.md) 同范围旧修订 8→1，重复 SELECT 未增加；未证实进程 RSS 或端到端时延改善。 [E09](E09-trackside-mac-retention.md) 合并规范 MAC 键在同一捕获时间下减少重复查询，但改变接口可见的快照年龄；不启用，真正不同的 MAC 键开销不变。 [E10](E10-heartbeat-page-loss-detail.md) Heartbeat 只为返回页中的车辆读取丢包详情，全局统计不变，同库 9 个完整 HTTP 响应一致。 [E11](E11-online-mr-task-reader.md) 任务只读句柄与 schema 枚举 720→1，完整 HTTP 一致但 Windows 句柄/替换及路径身份风险未解决，仅独立候选。 [E12](E12-ground-ping-projection-dedup.md) 收敛现有 Ping 三入口的重复投影和错误映射，21 个完整 HTTP 响应一致，生产净减 41 行；整体未减半。 [E13](E13-mesh-link-narrow-page.md) 普通历史宽窗窄页后再取原字段，25 个完整 HTTP 响应一致；选页指令约减少 72%（非现场时延）。 [E14](E14-ground-archive-point-projection.md) 72h 样本先按原规则选点再完整构造，17,288→170 个 Ping 点字典，23 个完整 HTTP 结果相同；无 RSS 或现场尾时延结论。 [E15](E15-ground-archive-byte-primitives.md) 移除重复摘要原语，24 个归档 HTTP 指纹一致，生产净减 45 行；不削弱锁、同 FD 及独立核验。[E16](E16-trackside-optical-first-write.md) 同事务取两侧光衰的重复 SELECT 32→16，锁/超时合同未变、无新增生产索引。 [E17](E17-mesh-archive-rust-gate.md) 三臂真实包导入/SQLite/21 HTTP 业务证据一致；同桥接 Python/Rust 端到端 P50 4.423/4.435s，仍默认 Python。 |
|C15|[34 项迁移台账](C15-module-migration.md)，每行列旧组件/API/服务、迁移决策、原验收准则及明确新链（如有）；D 切片摘要 `39c884a0`。|无新链时只指明待核入口，不将旧代码存在算为迁移。|


## 30 章：设计与实施

| ID | 原始章节（完整 MD 行） | 研发任务 | 证据索引 | 状态 | 缺口及下次交付条件 |
|---|---|---|---|---|---|
| CH01 | 总体建设目标（L21） | V2-A/D/F | A,B,C15 | PARTIAL | 实际工作台逐业务切换；核对六项最终目标 |
| CH02 | 总体技术架构（L59） | B/C/D | B,C15 | PARTIAL | 按 API→业务→仓储验证七层边界，默认兼容切换尚缺 |
| CH03 | 统一局点与数据目录架构（L103） | B/D | B,X | PARTIAL | 从隔离单站扩展到全目录、跨站拒绝和旧版恢复 |
| CH04 | 统一数据库与设备身份设计（L188） | B/D | B,S | PARTIAL | 安装点与更换史、跨机冲突和正式业务映射 |
| CH05 | 数据精简与查询性能设计（L356） | D/E | S,H,E | PARTIAL | 扩到大型热门视口，排除逐行身份与版本回查 |
| CH06 | 统一采集引擎（L448） | C/D | C,L | PARTIAL | 逐源迁移老默认，保留不同协议及并发限制 |
| CH07 | 原始数据优先存储（L533） | C/D | C,L | PARTIAL | 逐协议确认字节、文本及结构化记录边界和中断封段；[F18](../../development/V2-F18-fit-ap-direct-handoff.md) 实际注册 FIT-AP 任务的已登记 AP 仅在本侧 LLDP/光诊断均完整时单独交接；中断前已确认 CLI 文本保留，非传输帧。 |
| CH08 | 资源自适应调度（L628） | C/D/E | Q,L | PARTIAL | 真实低配负载联动、持久化及无静默丢弃 |
| CH09 | 软件启动、局点切换与按需加载（L741） | D/E/F | C15,E | PARTIAL | [E04](E04-site-runtime-context.md) 已核实普通 API 同一请求复用 Registry 快照；[F27](../../development/V2-F27-ground-stop-target.md) 隔离真实页面验证 A→B→A 的旧停止确认失效、迟到回执不串站；Windows 启动、完整 A→B→A 资源释放及污染仍待验 |
| CH10 | 实时查询与历史查询引擎（L819） | D/E | H,E | PARTIAL | 统一多粒度用户视口与实时 UI；缓存未命中不等于物理冷盘 |
| CH11 | 无人值守业务架构（L903） | C/D | C,L,H | PARTIAL | 完整旧无人值守生命周期、归档及双地址业务对账 |
| CH12 | MR 原始日志架构（L1018） | C/D | C15,C | PARTIAL | MR 原始片段回执以外，需失序、百万行增量和血缘 |
| CH13 | 统一时间系统与多源事件融合（L1106） | B/D/F | B,H | PARTIAL | 三种时间及可信度；跨机校准和因果待证 |
| CH14 | 统一通信质量历史回放（L1174） | D/E | H,E | PARTIAL | [D11](D11-ground-archive-target-ping.md) 支持归档 Ping 精确目标，[D12](D12-ground-loss-bucket-event-context.md) 支持同站明确时区事件与桶起点邻近证据；跨源、车辆/区间及导出仍待验 [F28](../../development/V2-F28-ground-playback-switch-clocks.md) 隔离回放视图分别显示接收、设备和定位时间依据，保留旧定位和缺失语义。 |
| CH15 | AP 接入、线路拓扑与车辆运行模型（L1271） | D/F | S,C15 | UNVERIFIED | AP 接入区间、线路方向及车辆多次经过的产品联调 |
| CH16 | 通信质量分析体系（L1349） | D/F | C15、[D13](D13-mesh-physical-ap-scope.md) | PARTIAL | 单会话物理 AP 信号统计可精确筛选；车辆×AP、可信度、切换及多层跨源模型待验；[D14](D14-vehicle-history-signal-evidence.md) 已接实际列车页面的按端别返回事件 RSSI 证据计数，非全量采样率和跨源模型。 [D15](D15-archive-observation-ap-identity.md) 仅追溯已有归档行的历史身份记录，不做当前库存倒推。 [D20](D20-archive-vehicle-ap-context.md) 既有 AC 归档事件下钻取同站、同会话、同车、同快照及原样时钟的观测，定位未证实独立列出；不充当切换因果或跨源模型。 [D21](D21-ground-archive-wmesh-switch-evidence.md) 既有 Ground 归档按单 MR、接收钟与 ≤24h 查看明确 WMESH 切换，保留原钟、重复原始行和不确定性；不推断因果、区间或物理身份。 |
| CH17 | 轨旁 AP、光衰与统一业务事实（L1454） | D/E/F | F,S | PARTIAL | 统一光衰采集时刻、业务时刻与场段汇总 |
| CH18 | 多电脑数据交换与局点升级（L1531） | B/C/D/F | X | PARTIAL | 完整跨机三方合并、发现、tombstone 和循环转发 |
| CH19 | 数据完整性与异常恢复（L1761） | B/C/D | B,L,X | PARTIAL | 多域提交恢复、异常退出后续可用性与正式数据零破坏 |
| CH20 | 原始数据归档、压缩与保留（L1822） | D/E/F | X,Q | PARTIAL | 按类型保留、受压暂停压缩、保护证据再安全回收 |
| CH21 | 专项工程与报告体系（L1899） | D/F | C15 | UNVERIFIED | 限定工程范围、可追溯报告及 Excel/WPS 实读 |
| CH22 | 解析器版本与数据重建（L2001） | B/C/D | B,H | PARTIAL | 版本变更定位受影响分区；原始证据不被重放覆盖 |
| CH23 | 统一任务中心与运行诊断（L2057） | C/D | C,L,Q | PARTIAL | 接入统一任务中心；UI 展示可靠进度而非回调自报 |
| CH24 | 开源技术参考与最终选型（L2153） | A/E | A,E | PARTIAL | 按同输入比较候选存储/Rust 边界；不扩大生产迁移 |
| CH25 | 性能基准与正式验收规范（L2207） | E/F | A,E | PARTIAL | 见下方原性能门禁；低配 Windows、8/24/72h 实测待验 |
| CH26 | 实施路线与迁移计划（L2303） | A–F | A,B,C15 | PARTIAL | 按 R0–R9 逐阶段留回退；真实路线非 A–F 别名 |
| CH27 | 架构红线（L2349） | A–F | C15,L,E | PARTIAL | 按 A01–A25 分别验证，架构脚本 12/12 不等同于红线 25 项通过 |
| CH28 | 最终总体架构全景（L2383） | B–F | B,C,H,X | PARTIAL | 从采集到工程分析的整机闭环未证 |
| CH29 | 架构冻结前的最终确认（L2396） | A–F | A,B,C15 | PARTIAL | 契约可冻结；全产品选型、资源目标及正式切换逐项签收 |
| CH30 | V2 最终建设成果（L2428） | D/E/F | C15,H,E | PARTIAL | 完整软件与工程验收交付，不能仅交采集/导入工具 |

## 25 条红线：不以脚本通过替代产品链核实

| 原编号 | 原约束 | 证据索引 | 整项状态 | 下次检查 / 缺口 |
|---|---|---|---|---|
| A01 | 禁止采集完成后才统一保存整批原始数据 | C,L | PARTIAL | 逐源故障注入并回读确认前缀 |
| A02 | 禁止解析、压缩、显示阻塞原始采集 | C,Q | PARTIAL | 后台压缩/显示并发阻塞和低配实测 |
| A03 | 禁止无界线程池、进程池、缓存及队列 | Q,C | PARTIAL | 各旧采集池、解析队列、失败可见性和压力释放 |
| A04 | 禁止所有高频事实重复保存长 UUID | B | PARTIAL | 核对所有高频表、迁移映射及索引体积 |
| A05 | 禁止重复保存无业务价值的字段 | B,E | PARTIAL | 逐事实列统计与无损业务摘要对照 |
| A06 | 禁止每条历史记录跨库查询设备身份 | S,E | PARTIAL | 关联批读、EXPLAIN 和真实规模重复访问计数 |
| A07 | 禁止启动时加载全部局点业务数据 | C15 | UNVERIFIED | 冷启动文件/SQL 访问轨迹和耗时 |
| A08 | 禁止局点切换时保留无用页面工作集 | C15,H | UNVERIFIED | 重复局点切换、取消、释放、RSS 和陈旧结果 |
| A09 | 禁止不同业务重复维护权威事实 | B,S | PARTIAL | 逐模块标出权威域和可重建投影 |
| A10 | 禁止普通 SSH 持久化不必要的 known\_hosts | C15 | UNVERIFIED | 验证普通 SSH 不留 known_hosts；中转/SFTP 例外独立 |
| A11 | 禁止仅凭 IP 或名称强制合并设备 | B,S | PARTIAL | IP 复用、跨站同名、同机更换及跨电脑冲突 |
| A12 | 禁止轻量包更新覆盖现场历史 | X | PARTIAL | 主从升级空缺非删除，验证完整现场历史保留 |
| A13 | 禁止将未采集认定为离线 | B,H | PARTIAL | 后端到前端逐状态验证 UNKNOWN、GAP、离线独立 |
| A14 | 禁止重复导入产生重复观测 | B,X | PARTIAL | 同包十次、跨机循环，区分不同采样/相同内容 |
| A15 | 禁止原始数据未持久化即报告成功 | L,C | PARTIAL | 从已测模拟源推广至所有适配器 |
| A16 | 禁止使用导入时间代替原始事件时间 | B,H | PARTIAL | 保留原始/设备/接收时间和未知时区 |
| A17 | 禁止将多源同一事件重复统计 | H | UNVERIFIED | 跨源身份、重复计数和来源血缘待验证 |
| A18 | 禁止虚构 RSSI 连续趋势及列车位置 | C15 | UNVERIFIED | 离散 RSSI/AP 观测，不填空、不断言轨迹 |
| A19 | 禁止普通软件升级无条件全库重建 | B,X | PARTIAL | 旧读取器回退、按版本增量且不重建无关库 |
| A20 | 禁止每个业务独立实现整套采集基础设施 | C,C15 | PARTIAL | 每项业务替代范围、兼容回归和旧路径退役 |
| A21 | 禁止静默删除未到期的原始数据 | X,Q | UNVERIFIED | 到期策略、引用保护、故障回滚及回收审批 |
| A22 | 禁止以牺牲正确性换取性能提升 | E,F | PARTIAL | 同输入校验指标、异常和尾部；未证明默认切换 |
| A23 | 禁止仅依靠高性能电脑完成发布验收 | A,E | PARTIAL | 真实低配硬件/Windows 待验，限制模拟非替代 |
| A24 | 禁止将推断关联直接认定为故障根因 | H,C15 | UNVERIFIED | 跨源证据与假设分列，验证报告归因措辞 |
| A25 | 禁止将尚未验证的性能目标描述为已完成成果 | E | PARTIAL | 保留原目标和样本条件，不将快路径外推至整机 |

## 20 个原验收场景：均未登记为现场通过

| 原编号 | 原场景 | 证据索引 | 状态 | 下一次实验 / 外部验收 |
|---|---|---|---|---|
| T01 | 全线交换机与 FIT-AP 并发采集 | C,F | PARTIAL | [F22](../../development/V2-F22-trackside-product-concurrency.md) 在实际注册任务及合成设备通道观察总连接峰值 3、交换机+AP 并行、计划外不接触、取消不再准入及原文保留。普通 FIT-AP 原文仍为批次、非逐命令确认；未验真实全线、Windows 或现场。 |
| T02 | 首次光衰更新及后续重复更新 | F,E | PARTIAL | [D19](D19-trackside-dom-sample-time.md) 区分两侧采样证据；[E16](E16-trackside-optical-first-write.md) 合成设备的实际任务首轮/重复落盘对账并复现外部写锁等待/拒绝，未证现场首次卡顿根因。 |
| T03 | 无人值守与历史回放同时运行 | C,H | PARTIAL | [D25](D25-ground-standard-archive-overlap.md) 同一 TEST app 内 STANDARD 模拟采集与只读历史归档重叠；断连不留下错误范围、8 条已持久 Raw 不撤销，C11 可排空。未验 F11 装配同机、现场和长稳。 |
| T04 | 主备 IP 独立数据对账 | B,C | PARTIAL | 9 号线既有证据及 F15 合成原生 Heartbeat 的已登记主备与 0/NULL 验证是局部证据，不代替完整多源与现场对账。 |
| T05 | MR 原始日志百万级流式解析 | C15 | PARTIAL | [D28](D28-online-mr-mesh-bounded-split.md) 独立候选对 999,999 行合成旧格式做输入分块，全部字段与原字节 SHA 同；实际产品链只对照 6/240 块，候选未启用。整链融合、影子身份及 Windows 尚未验证。[D30](D30-online-mr-database-summary-response.md) 单独修复既有摘要路由的 DTO 500，不用于替代百万解析验收。 |
| T06 | MR 日志事后导入及历史补充关联 | C,H | PARTIAL | [D31](D31-online-mr-late-source-rebuild.md) 实际 Worker 修复迟到原文被相同 Schema 误略过；已读回独立时间、追加及历史有效期，失败保留原库。现行 stat 指纹非内容 SHA。[D33](D33-online-mr-main-link-clock-provenance.md) 将主链路设备报告、采集前缀与来源未知区分，保留旧字段及排序；不代表通用导入或现场。 |
| T07 | 车辆段、停车场及车站业务完整性 | F,C15 | PARTIAL | [F21](F21-trackside-typed-location.md) 用实际 HTTP 和导出 Worker 对账三类型：同名站/段以稳定归属统计光衰、原按名称筛选仍双命中，空场保留零项，错站拒绝。本证据为合成产品路径，不替代真实线路、全功能或 Windows。 |
| T08 | A → B → A 多次局点切换 | C15,F | PARTIAL | [D24](D24-trackside-site-switch.md) 两 TEST 站同键轨旁 AP、真实热切、浏览器取消及旧 Ground 工作者退出已验；不代替全模块 / 实地采集退出或 Windows。 |
| T09 | 主机无 FIT-AP、从机独立发现后汇总 | B,X | PARTIAL | [F19](../../development/V2-F19-fit-ap-field-return.md) 在两套隔离产品通过明确的现场发行/回传接口和独立 SHA，保留 FIT-AP 物理实体与两个 AC 关联；同名同址不同实体、未携带对象保留，重放 0。[D32](D32-field-return-storage-panel.md) 增加现有桌面面板显式手工核验与失效处理。普通轻量包不携带此权威，物理多机、Windows、签名认证仍未验。 |
| T10 | 轻量包 V1 直接升级至 V5 | X | UNVERIFIED | [F20](../../development/V2-F20-lightweight-generation-evidence.md) 执行原 Git 轻量 V1 导出与旧预览，现行 HTTP/冷 Worker 按版本拒绝且零写入；原 V4→当前外层 V4 的导入/回读/回滚验证另记。未发现外层 V5 合约，不以子表版本或相邻用例代替 V1→V5。 |
| T11 | 同一数据包重复导入十次 | X,B | PARTIAL | [F01](F01-lightweight-repeat-import.md)：现有轻量包实际 Worker 首次导入后同包十次重放、错站拒绝，[F02](F02-native-transfer-handoff.md) 原生包跨运行暂存核验通过；[F03](../../development/V2-F03-single-syslog-receiver.md) 单条合成 Syslog 已验证独立接收、离线重放新增 1 后 0；整包重复入库、多源、Windows 桌面链未验；[F04](../../development/V2-F04-single-quick-ping-raw-receiver.md) 只接收单条 Quick Ping 原文，未历史重建。 [F05](../../development/V2-F05-single-quick-ping-parser-context.md) 新单条带采集凭证可同构离线解析，未写 History。 [F06](../../development/V2-F06-single-quick-ping-history.md) 新采集单条可信样本经现有离线入口入 History，冷重放零新增；无页面读回或整批证据。 [F07](../../development/V2-F07-quick-ping-ground-history-reader.md) 既有归档页可显式读一条已核验事实；非批量、多源或 Windows。 [F08](../../development/V2-F08-finite-quick-ping-receiver.md) 同站点同流 2–32 条受信观测验真后接收 Raw、回执及封段，可独立进程恢复；只承诺 Raw 接收。 [F09](../../development/V2-F09-finite-quick-ping-history.md) 明确登记的 2–32 条同流记录可经现有离线回放，同库事务发布 Catalog/History，在原归档页读回，重复新增为 0。[F10](../../development/V2-F10-selected-dual-ground-replay.md) 在同一隔离产品进程显式选择独立 Quick Ping/Syslog，坏源不污染另一已提交来源，冷重放新增 0；未验任意整包、跨源事务、全源或跨电脑生产切换。 [F11](../../development/V2-F11-ground-replay-preflight.md) 隔离产品增加按来源只读预检，32 条 Ping + 1 条 Syslog 分别交接、重放、历史查读和冷重试，重复新增 0；[F12](../../development/V2-F12-native-ground-sender-handoff.md) 采集时记录受信见证，一键双源隔离闭环，见证失败不抹去已落盘 Raw；[F13](../../development/V2-F13-heartbeat-native-shard-handoff.md) Heartbeat 独立登记和整档验证，拒绝尾片/强退前缀；[F14](../../development/V2-F14-heartbeat-timed-qualification.md) 新的显式计时分片只读核对合格回应或超时与在线 parser 一致，旧分片与诊断保留原语义；[F15](../../development/V2-F15-heartbeat-managed-history.md) 新计时分片经托管 Raw 和原站点凭据进入既有隔离离线/归档读链；仅合格采样写 History，诊断只登记 Catalog，移走收件档后独立冷重放新增 0。未验现场、长时持续采集或多机。 |
| T12 | 多电脑循环转发数据 | X | PARTIAL | [D26](D26-lightweight-roundtrip.md) 两个隔离根的真实 HTTP 与各自 Worker，A→B 及 B 新导出→A 实证增量、重复 0、A 独有保留与冲突拒绝。物理多机、认证、三方合并、tombstone 未验。 |
| T13 | 主机删除设备后保留历史 | B,X | PARTIAL | [D27](D27-device-deletion-evidence-retention.md) 既有两站 Ground 归档、History V2 和旧 UUID 报表在删除、同 IP/整数 ID 复用后维持。设备管理提供显式光模块历史保护，发现原记录即拒绝，不自动归档；旧永久删除仍会清设备专属历史。其他数据域、地址视图、tombstone 与现场未验。 |
| T14 | 采集、导入、压缩过程中异常关机 | L,B | PARTIAL | 进程退出非断电；三类写入窗口与恢复逐一注入 |
| T15 | 磁盘空间逐步耗尽 | Q,L | PARTIAL | [D23](D23-syslog-ingress-budget.md) 显式 STANDARD 暂存容量和空闲保留线，在注入盘故障时原前缀保留、缺口阻止完整归档。未实测全盘渐满、跨进程续开与全源治理。 |
| T16 | 无人值守停止并归档 | L,C | PARTIAL | [F23](../../development/V2-F23-ground-stop-and-archive.md) 实际每日任务拒绝同日别代 Raw 重新登记、打包或清理；无冲突两次 ZIP 独立核验，投影待恢复/Raw 缺口/ZIP 失败分别报告。受管双源单独走停机、保留 4 条确认 Raw，不发统一包；每日停止仍保留常驻 Ping，手动 Quick Ping 单独停止。[F24](../../development/V2-F24-ground-archive-outcome.md) 保留现存原文的归属索引，并在产品历史/操作视图区分冲突、待恢复、缺口和 ZIP 状态，不自动修复。[F25](../../development/V2-F25-ground-stale-stop.md) 隔离真实 HTTP 验证迟到停止不能重开已归档的运行。[F26](../../development/V2-F26-ground-stop-mode-receipt.md) 重叠请求保留先受理的方式，明确提示未切换；仅云端隔离。[F27](../../development/V2-F27-ground-stop-target.md) 新停止请求绑定站点和运行，错目标不写。未验现场/Windows或外部写入互斥。 |
| T17 | 8 / 24 / 72 小时长期运行 | Q,E | LOCAL_REQUIRED | 持续混合负载，记录实际有效小时、资源与释放 |
| T18 | 安装版与免安装版实际运行 | C15 | LOCAL_REQUIRED | 用户 Windows 安装版/免安装版真实打开、升级和回退 |
| T19 | 低配置环境下自动资源降级 | Q,E | LOCAL_REQUIRED | 4C/8G、2C/4G 真机和降载优先级 |
| T20 | 原始数据、结构化事实、报告结果对账 | B,H,X | PARTIAL | 逐源原字节、结构化事实、工程报告贯通对照；[F18](../../development/V2-F18-fit-ap-direct-handoff.md) 仅可独立核验 FIT-AP 两条本侧响应，未发布 History、业务报告或现场结果。 |

## 原路线：R 不是内部任务编号

| 原编号 | 第46图原名称及范围 | 研发任务 | 证据索引 | 状态 | 下次交付条件 |
|---|---|---|---|---|---|
| R0 | 现状审计与性能基线：历史提交、重复代码、采集路径、数据库、现场数据 | V2-A / E | A,E | PARTIAL | 已有审计和局部基线；真实业务与低配基准补全 |
| R1 | 架构与数据契约冻结：目录、整数身份、事实模型、原始格式、交换协议 | B | B,X | PARTIAL | 冻结已实施范围；兼容及变更按版本记录 |
| R2 | 统一采集与原始存储：流式落地、有界缓冲、资源调度、恢复机制 | C/D | C,L,Q | PARTIAL | 实际多协议接入、资源仲裁、恢复可用性 |
| R3 | 基础资料与身份重构：静态库、线路拓扑、AP 点位、多电脑身份 | B/D | B,S | PARTIAL | 扩展拓扑、物理安装和跨机身份 |
| R4 | 动态事实与任务系统：统一解析、批量写入、任务生命周期 | B/C/D | B,C,L | PARTIAL | 更多事实、任务终态及可重建投影 |
| R5 | 历史混合存储与查询：存储基准、时间索引、维度投影、按需加载 | B/D/E | B,H,E | PARTIAL | 分区 Catalog、维度、长时间分页及 UI |
| R6 | 数据交换与归档：轻量包升级、增量导入导出、压缩恢复 | B/C/D/F | X,B | PARTIAL | 跨机发布/往返、保留与压缩恢复 |
| R7 | 无人值守与 MR 融合：实时监测、原始日志、统一事件时间轴 | C/D | C,H,L | PARTIAL | MR、无人值守与可信时间轴的完整汇合 |
| R8 | 通信质量分析工作台：历史回放、车辆、AP、切换、区间及工程报告 | D/F | CH16,C15,H | PARTIAL | D20 已接入既有 AC 归档同快照的车辆/AP/历史标签，只读且验证；可信切换事件、跨源模型与专项工程工作台未验。 |
| R9 | 完整迁移与正式发布：真实数据对账、低配验收、长稳、安装包 | F | A,C15,E | UNVERIFIED | 真实线路、长稳、低配及 Windows 交接；不发布、不合并 main |

## 旧版 34 项：与 C15 同步，不复制旧路径台账

| 原表行号 | 原模块 | 迁移意图 | C15 基础状态（非正式切换） | 增量证据或下一步 |
|---|---|---|---|---|
| M01 | 设备管理与设备档案 | REUSE / P1 | 底座相邻证据 | S：名称/位置同快照；详情、分页及历史仍待切换 |
| M02 | 设备采集／批量诊断 | REFACTOR / P0 | 局部接入 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M03 | SSH/Telnet 终端 | REUSE / P1 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M04 | 组织、线路拓扑 | REUSE / P0 | 底座相邻证据 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M05 | 轨道基础资料、关系 | REFACTOR / P0 | 底座相邻证据 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M06 | AP 布点与工程设计 | KEEP / P1 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M07 | AC 管理和 FIT-AP 资源 | REFACTOR / P0 | 相邻证据 | F：仅单 AP 的目标历史，不是 AC 资源发现 [D17](../../development/V2-D17-AC-inventory-receipts.md) 验证必需清单失败不覆盖有效库存、权威空表仍可发布；并未宣称全资源迁移。 |
| M08 | AC MESH Link | REUSE / P1 | 隔离接入 | [F17](../../development/V2-F17-ac-mesh-command-handoff.md) 现有手动/常驻 C08 仅为正常完成的独立轮次交接逐命令已解码原文；失败/取消保留 Raw，不提升为业务解析或 D17 清单。 |
| M09 | 轨旁 AP 业务与光衰 | REFACTOR / P0 | 局部接管 | G05-B：无 AP 规划时实际业务、站点统计仍可生成；主表/主导出已统一规范 12 字段（`457fcbed`、`d0177da0`、`b04d99fd`），相关 Python/Renderer 定向证据已登记。仍需光衰/LLDP 首次发现、Windows Electron、实际采集引擎和现场数据对账；不等于 V2 默认采集完成。 |
| M10 | 无人值守生命周期 | REFACTOR / P0 | 隔离接入 | L：D09 回执优先、D10 已关闭代次拒绝重读；[D22](D22-syslog-projection-backpressure.md) 区分原始缺失和待投影，未完成不生成归档。[D23](D23-syslog-ingress-budget.md) 显式暂存预算区分接纳与缺口；旧默认不变。 |
| M11 | Quick Ping | REUSE / P0 | 隔离接入 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M12 | Heartbeat | REUSE / P0 | 隔离接入 | C/L：D03 隔离停止和代次拦截 |
| M13 | Syslog | REFACTOR / P0 | 隔离接入 | H/L：D04、D06 单 Syslog 和 D09 封段证明；[D22](D22-syslog-projection-backpressure.md) 投影写堵时保护已收 Raw，[D22c](D22c-syslog-recovery-integrity.md) 副本坏行不越游标，压缩复验不切换文件；整体容量/低配待证。 |
| M14 | 历史归档/回放 | REFACTOR / P0 | 局部接入 | H/E：D11 按地址与 D12 丢包邻近时间证据已接旧页，不新增缓存；[D22c](D22c-syslog-recovery-integrity.md) Syslog 可按 Raw 补回待恢复项，非完整跨源回放。 |
| M15 | 车载 MR 在线/离线会话 | REFACTOR / P0 | 局部接入 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M16 | MR 原始 MESH 日志 | REUSE / P0 | 隔离接入 | [F16](../../development/V2-F16-online-mr-repeat-handoff.md) 既有 Online MR worker 的 MESH / Channel Busy 解码片段按来源和主备独立封段、复验；未离线解析、非网络帧、未现场验。 |
| M17 | 车辆主备映射与在线信息 | REUSE / P0 | 相邻证据 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M18 | 通信质量模型 | REFACTOR / P1 | D13 单会话 AP 精确范围；完整模型未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M19 | 任务中心、队列与结果 | REFACTOR / P0 | 局部接入 | H/L：D05/D07 终态只读与受管作业；非全局任务中心 |
| M20 | 多局点/导入导出 | REFACTOR / P0 | 局部隔离证据 | [D26](D26-lightweight-roundtrip.md) 真实提交/Worker 冻结应用、数据、锁和 authority，拒绝错域/过期与冲突；旧无根任务要求重提，未开覆盖或自动重映射。 |
| M21 | 配置采集/Netconfig | REUSE / P1 | 部分 | [D18](D18-config-fetch-command-receipts.md)：现有配置中心已登记任务逐条保存规范化解码文本及回执；未确认正文不发布新快照，重复正文重用版本。非传输原始字节、跨文件原子、月度清理或 Windows/现场验收。 |
| M22 | 文件管理、SFTP 与诊断导出 | REUSE / P1 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M23 | 轨旁报表、Excel/WPS | REUSE / P1 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M24 | 网络工具、计算与扫描 | KEEP / P2 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M25 | 本机流量工具 | KEEP / P2 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M26 | 本地网络服务 | KEEP / P2 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M27 | 系统配置、版型与升级 | REUSE / P1 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M28 | 运行维护与诊断 | REUSE / P1 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M29 | 库升级及回滚 | REFACTOR / P0 | 底座相邻证据 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M30 | 命令参考与业务日志 | KEEP / P2 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M31 | 系统工具目录 | KEEP / P2 | 未切换 | 按 C15 本行原验收准则验证产品调用、默认行为和回退 |
| M32 | 独立旧 Syslog 工作区 | DEPRECATE / P2 | 旧入口兼容 | 保留深链，回归导航，不恢复独立工作区 |
| M33 | 历史远端执行 Agent | DEPRECATE / P2 | 禁止恢复 | 维持禁用远端执行边界，不列为待实现 |
| M34 | 完整跨源通信质量模型（V2 新目标） | REFACTOR / P1 | 未达产品目标 | [D34](D34-archive-section-label-evidence.md) 区分可对照的归档标签、冲突或缺失，明确工程区间未知；构建真正跨源模型、血缘、置信度及工程报告仍未完成 |

## 原目标、继承与收口门禁

1. **原性能门禁**（25.2–25.4）：低配启动 ≤5 s、基础局点切换 ≤2 s、历史视口 P95 ≤500 ms、原始落地 P95 ≤250 ms、低配/标准图表 ≥30/60 FPS；已确认数据丢失、重复观测、跨站污染、遗留连接均应为 0；长时不得无界增长。低配 4 核/8 GB、极限 2 核/4 GB；云端限制不能替代 Windows 真机。在确定数据量、并发和时长前均为目标，不是当前成绩。
2. **E 性能及代码规模：PARTIAL**。100 倍核心路径、生产代码净精简 50% 保留为目标，尚未证明。E02 非整机冷启动或全功能基准。下次按路径记录 P50/P95/P99、CPU、RSS、I/O、队列、连接数、完整结果摘要、净增删规模和功能覆盖；区分应用、SQLite、OS 与真正冷盘。新业务缓存禁用，SSH Relay/SFTP 必要临时进程内缓存例外。退役前先核实兼容和回退。
3. **冻结资产：PARTIAL**。8.6 冻结对象 b8ae8de960804b4803470a5e04c9ada31eda036c 单独归档；V2 对照 X 的格式边界、B 的历史映射、C 的产品存储和 H 的历史读取。9 号线既有原始数据核验只对当时样本有效，不重新声称 V2 全产品已过；10 号线缺独立可信 SHA，F 保留缺口。禁止以历史 JSON 冒充原始帧，不混线，不用合成替代实测。
4. **旧整改继承：UNVERIFIED（逐项待对账）**。NC-FIELD-013～027、068、069 不因旧分支存在即认定已继承。D/F 在新产品实际入口逐项登记旧验收基线、继承/等效/定向迁移、逐字段测试及旧读回退。特别保留：光衰两种时刻、场段统计、轻量包、普通 SSH、交换机与 FIT-AP 并行、缓存例外、CPU/RSS、原文先落盘及 TEST 数据库隔离。
5. **正式切换门禁**。云端先验证功能入口、权威存储、完整结果、失败恢复、旧路径回退和可迁移范围。Windows 安装/便携、原生 Electron、低配长期组合负载和现场链路分别留给本地，不以 Linux 或模拟设备代替。禁止写正式库、连接现场、发布或合并 main。R9 未开始正式发布。
6. **维护方式**。每个稳定切片只改受影响行及引用证据：登记真实入口、测试/提交、数据与局点边界、退役前置及下一步。独立复核通过只升级相应条目；不另起全量审计、不因文件或测试增加升级章节完成度。
