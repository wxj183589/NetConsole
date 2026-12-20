# NetConsole V2 全项目研发与验收台账

本表长期滚动维护产品阶段 R0–R3，不是发布证书，也不是[原始架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md)的原 R0–R9 路线编号。唯一交付分支为 GitHub nc-v2；main 保留、不合并、不改。既有 [C15 34 项模块清单](C15-module-migration.md#34-项台账)覆盖 M01–M34（KEEP 6、REUSE 13、REFACTOR 13、REPLACE 0、DEPRECATE 2），是旧路径、长期处置及逐模块原验收条件的权威。本表按 ID 连接，不重做 G03 全量审计，只补最新证据、缺口和依赖，迁移决策不是切换授权。

状态：NOT_STARTED 未开始，IN_PROGRESS 进行中，ISOLATED 仅隔离入口，PARTIAL 局部接入，PASS_WITH_EVIDENCE_CAVEATS 指定证据边界下通过，PASS 指定验收通过，BLOCKED 有先决阻塞，ACCEPTED 完整产品/现场验收已签，LEGACY_RETIRED 旧入口确已退役。默认、Windows、现场、退役各自取证；无证据不推断通过，不以提交数估算进度。

## 主任务与验收依赖

| 阶段 | 模块 / 任务编号 | 状态 | 旧版能力 → V2 实现和测试证据 | Windows | 现场 | 阻塞 → 下一步 | 正式 SHA 或证据定位 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R0 | Git、架构与台账 PC-00 | PARTIAL | 旧版历史保留；单 nc-v2、Git 对象可恢复、ROG 正常快进和独立回读；C15 全 34 行及现有 12 门 | ROG 实际中转；完整 L4 未通过 | 不适用 | 固定 HEAD、父树、证据来源、合同版本；仅补缺证 | [C15](C15-module-migration.md)、[原架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R0 | 数据分层、身份与旧依赖 PC-01 | PARTIAL | 旧 SQLite/文件兼容；Raw/Facts/Derived、Static/Dynamic/Jobs、稳定身份与局点隔离已有底座 | 分项隔离 | 未验 | 核对事实源、兼容读取和所有者。F 可逐模块退役已替换的旧运行源码；保留仍有效的历史读取、迁移和数据 | [原架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R1 | Windows Syslog PC-10 / A/W | ISOLATED | 旧 Ground Syslog 仍默认；真实 UDP→私有 NTFS Raw→WAL/FULL 回执，三点进程中断保全。副本核验 0/0/1，拒错代次、摘要、范围；当前 Windows 22 项、Linux 32 项（4 Windows 专项跳过）。`8ea8bce6` 将原接收来源与 Raw 回执绑定；`7298d5aa` 仅对同一 TEST 接收器干净关闭的已封段原件整批只读核验，旧版或混合回执只给汇总 | ROG 真实隔离；未验原件冷恢复、断电或 Electron 正式装配 | 未验 | 把确认结果接入隔离冷启动只读消费入口；禁止删 WAL、伪封段或提前切默认 | 14ab43d4ac6b892675f3e9e610bed3a0954ff3bb |
| R1 | Quick Ping PC-11 | ISOLATED | 旧手动采集/历史；真实 worker + 合成 fping 已核进程退出、停机排空和切站拒旧。隔离回执将 fping 进程原字节与解析时间、超时在同一确认事务中持久化；`cfe6fe25` 使写入和缓冲刷新成功后才更新统计，Windows 写入失败和仓储定向 10/10；不是 fsync 回执 | Windows 本机回环已验旧 API → 实际 fping → 停止及冷读历史（`f293e17e`）；新回执未接入 Windows 产品 | 未验 | 固定真实产品进程、局点及目标身份；验证 Windows V2 Raw 和 A→B→A。旧历史不是 Raw | [C15 M11](C15-module-migration.md) |
| R1 | Heartbeat / 基础采集 PC-12 | ISOLATED | 保留旧驻留路径；隔离分片有 Raw 与回执、GAP 不填零；Windows 私有 TEST 句柄已验证 Raw 先同步、回执与原计时同事务、封段与正常关闭后的重开。固定本机回环已走实际随包 fping；关闭后整批证据可通过受认证的 Ground 历史 TEST 接口读回。无真实设备或异常 WAL 冷恢复证据；未确认尾部禁止封段。终态落盘未确认时禁止假停用或提前重启 | Windows 本机 3 次真实回环探测；受保护历史 1 项 NTFS 和 7 项产品回归；不代表驻留全模块通过 | 未验 | 依赖 PC-10/PC-15；调度、身份/重试/故障恢复先取证，不把历史当实时帧 | f812f405fe3d83e922d701145d3f40741a97fe62；[C15 M12](C15-module-migration.md) |
| R1 | 轨旁 AP/AC PC-13 | PARTIAL | 旧交换机/AC/FIT-AP、LLDP/光衰；无规划可用，Vue/XLSX 同序 12 列；显式零/迟到及首次发现有定向证据；AP 主表分组筛选与显示用同一份结果，明确空组不以旧组填补 | AC 定向 4/4；既有杭9/10 开发数据隔离对账 336/958 行，不是当前采集或原生 Excel/WPS GUI | 未验 | B 已恢复产品研发；普通 Electron 更新光衰仍需把受信 Raw 确认接入登记 Worker。杭9/10 独立保留缺证；V5/V9/ZTE/Excel/WPS 分别取证 | a70a0513e8a1d9ac3228b1179b232f1bbc63d996；[C15 M07/M09/M23](C15-module-migration.md)、[原架构矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
| R1 | 地面无人值守 PC-14 | PARTIAL | 旧实时/停止归档/回放；隔离 HTTP 覆盖目标、重叠、晚到、ZIP、Raw 缺口及只读终态；ZIP 已就绪但终态回执未写时，冷恢复保留已记录的原件清理状态（不重删）；隔离产品关闭后旧入口拒绝新的采集和回放，已接纳同步请求不据此认定排空；`392907de` 冷恢复仅在结束运行与同运行 FINALIZING 回执完全吻合时保留具体 Syslog 失败码，不造 ZIP 或判 READY（Linux、Windows 各 6/6） | 未验全源 Windows 正式链 | 未验 | 依赖 PC-10/11/12/15；普通 STOP 不是 READY，手动 Quick Ping 仍独立，不承诺全源一键归档 | [原架构矩阵 T16](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md) |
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
| M13 Syslog | REFACTOR / P0 | R1 / PC-10 | ISOLATED | 真实 Windows TEST UDP、原件保全、私有副本核验；未开启原件自动冷恢复；新回执保留来源，干净封段可整批只读验证；不是重启时的完整产品历史 |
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
