# NetConsole 更新日志

## v1.5.30 - 2026-12-22（V1 FIT-AP / 轨旁 AP 性能维护）

### 性能与稳定性

- Raw Capture 按执行编号线性分组，降低 FIT-AP 大批量原始归档的重复扫描和 JSONL 编码峰值内存。
- FIT-AP 与轨旁交换机采集使用有界在途任务和共享连接许可；停止/取消可退出等待并保留已完成结果。
- 任务终态优先收口，任务中心使用轻量摘要快照并合并高频进度更新，减少数据库、WebSocket 和 Renderer 刷新放大。

### 兼容性与边界

- 保持旧数据库、Raw 内容和既有业务接口兼容，不复制或修改完整真实数据根。
- 当前版本已完成定向自动化验证；真实设备、Windows Electron 手工链路、规模性能对照、长稳和正式发布验收仍需单独完成。

## v1.5.29 - 2026-12-17（8.5.7 本地交付收口）

### 新增功能

- 补齐 MR CT/CW 双地址在线、离线、单端异常、恢复、Syslog 身份和历史回放矩阵；地址冲突或无法确认身份时保持隔离，不猜测归属。
- Raw Capture 与 Replay 支持按 AP 稳定身份和执行批次选择结果，校验 ZIP 结构、CRC、命令摘要、顺序和局点/会话边界；下载租约与 Windows 进程身份校验保护并发清理。

### 功能改善

- AC 批量任务统一轮询和代际隔离，终态持久化去重，覆盖取消、停止和迟到响应。
- 轨旁 AP 将 AC/LLDP 运行证据、工程几何、站点分配和物理端口关系分层，完善规划点位、站序和 13 列导出的一致性。
- 控制台分屏、同步输入、终端默认配置及 Ground/Heartbeat/Syslog 历史读取继续沿用稳定任务与数据边界。

### 性能与安全

- Raw Capture 增加容量/剩余空间双重保护、原子归档、摘要索引、失效候选回收和敏感字段脱敏；不复制完整真实数据根。
- 保持现有 SQLite schema、数据兼容性和 `D:\NetConsoleData-dev` Authority 不变；8.6 数据库专项、短 UUID 和整数映射未实施。

### 已知限制

- 真实设备写入、低配慢盘长稳、200/500 现场压力、WPS 写回、安装/升级/卸载全生命周期和 CI/远程验证仍需外部条件；本地自动化通过不等同于这些验收已完成。

## v1.5.28 - 2026-12-15（统一局点轻量包最终收口）

### 验收收口

- 将局点管理中的两个重复轻量包入口统一为唯一的「导出轻量包」，保留五种最终导出类型。
- 取消轻量包历史工作簿选择、路径/ID 绑定和导入恢复；不附带历史工作簿，其他 Excel/WPS 业务保持不变。
- 取消轻量包密码及 AES-GCM/Scrypt 专属封装；账号、密码和连接参数随受控 SQLite 投影迁移，密码不进入 manifest、日志或报告。
- 固定设备管理、设备档案、轨道交通基础资料、组织结构、轨旁 AP 业务和地面无人值守配置六类数据范围，保留 ZIP、SHA-256、最新 Schema、稳定 ID、幂等和事务回滚校验。
- 退役旧轻量包格式与无消费者的专属凭据封装代码；旧包明确提示重新导出，不执行旧协议迁移。

## v1.5.27 - 2026-12-15（局点导出与 AP 工程轻量包）

### 问题修复

- 修复最新数据库投影仍写入已退役 `ac_fit_ap_resources.mileage` 等字段，导致局点导出失败的问题；新建库与导出投影使用同一当前字段集合。
- 轻量包导入导出补齐六类工程数据、ZIP checksum、稳定 ID/关系校验和重复导入保护；无人值守仅携带配置，不携带运行历史或原始采集数据。

### 安全与边界

- 轻量包保留设备凭据，但凭据单独使用密码保护的 AES-GCM 封装，不写入普通 JSON、manifest、checksum 或日志；导入时输入包密码恢复。
- 不复制 SQLite 整库、历史数据库、MR/Heartbeat/MESH/Syslog/Ping 原始文件、缓存、测试数据或诊断产物；本轮不修改生产数据。

## v1.5.26 - 2026-12-11（Full/Portable 发布候选）

### 新增功能

- **AP Identity 与自动归属**：统一 AP MAC/身份标准化、精确关联、人工关系保护、历史与审计；HZL10 已交付 805 条关系，67 条 `AC_FIT_AP_INFO_MISSING` 继续等待权威 AC/FIT-AP 资料，未猜测或创建虚假关系。
- **AP 布点设计**：保留左右线/区间设计画布、稳定点位 ID、草稿发布、历史恢复及 15 列 Excel/WPS 导入导出契约；缺失的原始工程工作簿、工程端点和现场资料不冒充已验收。

### 功能优化

- **控制台与会话日志**：Telnet BS/DEL 退格和 SSH 原始退格行为分离，日志保留完整命令与 `---- More ----`，不记录逐按键 INPUT，导出不带无效退格控制码。
- **无线管理兼容性**：补齐 H3C Comware V5 AP Model、V5/V7/V9 AP Group 及 `wlan ap all`/`wlan ap-group` 解析、分组采集和历史回放链路；V5/V9 现场设备验证仍保持未完成状态。
- **组织结构与基础资料**：支持建设阶段、调试/收集属性、批量维护、设备到接口的默认继承与独立覆盖，并以稳定站点/区间/交换机/FIT-AP 关系投影工程上下文。
- **Task Center**：优化多条件筛选、任务详情、日志分页和大型结果读取，保持 SQLite + Blob-first、数据保留策略及旧任务库兼容。

### 问题修复与性能

- 修复旧 tasks 数据库迁移顺序和日期筛选截止边界，补充筛选索引和任务查询性能证据。
- 优化 AP/设备/无线资源的批量读取、身份投影、LLDP 与双侧光衰历史保留，减少重复查询并保留真实采集时序。

### 发布边界

- 本版本统一 Full Installer 与 Full Portable 的产品版本和构建身份；不新增数据库迁移，不修改生产数据根。
- 真实 Windows 安装/升级/卸载、Excel/WPS GUI、现场设备及长稳验收按发布报告分别记录，未执行项不标记为 PASS。

## v1.5.25 - 2026-12-09（发布候选）

- **数据恢复与完整性**：继续收口九局点恢复后的设备身份、AC/FIT-AP、LLDP、双侧光衰和附件引用对账；保留可复核的 SQLite 完整性、外键、隔离切换和回滚证据，不重复迁移正式数据根。
- **设备与无线查询**：优化 AP 身份索引、批量资源查询和跨进程读取，保持实际 AP 身份、设计点位和工程归属分离；FIT-AP 资源列表与详情复用同一稳定身份投影。
- **光衰与 LLDP**：双侧光衰按真实采集时序维护 current/previous，失败时保留上一有效值；完整 LLDP 快照能够记录邻居消失、恢复及最后有效关系。
- **实时数据**：补齐 MESH/MR 原始数据的隔离归档、解析结果维护和可追溯回放边界，保留来源、时间和校验信息。
- **桌面界面**：统一第三栏详情与工程上下文使用 NcFloatingWindow，补充光衰证据展示及设备/无线工作台的批量查询状态。
- **组织结构区间关联（PARTIAL）**：正式区间映射使用稳定 `interval_uid`，同一物理区间共享上下行身份，设备列表和详情能够投影已核验的正式区间；康慈路名称来源及其余人工核验项仍待权威工程资料确认，未将待核验内容写成已完成。
- **AP 布点设计（PARTIAL）**：保留杭州10号线二期、三期及杭德线现有草稿、稳定点位 ID、原始工作簿和正线范围保护，支持预览、对账和导出链路；工程端点/里程/站名资料未确认的记录继续标记待核实，未虚构点位或覆盖非正线数据。
- **生命周期治理**：将测试数据、回滚候选、验收证据和发布制品按 Workspace 归属管理，构建复用现有缓存和 Golden 样本，禁止把临时测试数据写入正式数据根。

> 本版本目前为构建候选。TASK-02 正式区间关联和 TASK-03 正线 AP 布点仍为 PARTIAL；真实 Windows 安装升级、现场设备与长稳验收不在本轮构建中执行。

## v1.5.24 - 2026-12-08

- 明确设备档案、无线管理和轨道交通工程数据职责，AP 设计点位与运行资源通过稳定身份显式关联。
- AP 与交换机光衰分别按真实采集时序更新当前值和上一有效快照，失败记录保留上次有效读数，重复状态不追加新快照。
- LLDP 完整采集识别邻居消失与恢复，保留最后有效邻居及人工处理记录。缺少完整性证据时保留已有关系。
- 优化设备与无线资源读取、跨进程 AP 身份索引及采集结果的持久化，补齐旧版数据结构兼容与定向回归。

## v1.5.23 - 2026-12-07

- 杭州地铁 9 号线开发局点导入一期 490 个唯一设计点位及 20 对正式区间。34 个出入线点位保留辅助线路里程，36 个库内及过渡点位保留身份并等待测绘。
- AP 工程轻量迁移包携带组织节点、双名称、正式区间、设计版本及关联引用。新版不携带设备密码或设备库存。支持预览后合并到已有局点，保留旧包读取和重复导入保护。
- 正线车站支持独立维护工程名称、正式站名与来源，可按工程名和历史名称查找。已发布工程预览按组织节点稳定 ID 显示现行站名。
- 设备视图新增批量工程迁移预览，列出逐台版本、方向、正式区间及历史数量；区间换号需要迁移依据。
- 资料限制：昌达路车辆段 18 个出入线点位的正式别名待核实，二期工程及运营状态以最新公告为准。

## v1.5.22 - 2026-12-04

- 轨道交通新增独立的 AP 布点设计工作台，可维护工程草稿、预览自动布点、导入导出 Excel 并发布设计版本。组织结构展示已发布点位，支持人工管理与实际 FIT-AP 的关联。

- 组织结构的车站区间视图新增双线 AP 布置图，按物理区间、正式公里标和工程所属车站展示 AP，并保留归属待配置及特殊区域 AP 的详情入口。
- AP 布点设计、双线区间图和点位详情统一将工程公里标四舍五入显示为整数米，保留原始里程和前序 AP 距离精度。区间展示使用组织结构名称，导出的工作簿保留可回读的关系。
- AP 布点设计新增工程结构导航、工程线路轴和属性面板，并支持线路端点、多段长短链、独立辅助线路、区域统计和历史版本恢复。
- AP 布点设计按实际工程阶段组织基础资料、CAD 基准、正线工程条件、正线与出入线布点、场段人工数量和统计。全线 AP 汇总区分设计点位和人工数量，并可随工作簿导出。
- AP 布点设计新增独立成果预览。可查看保存版本、切换左右线与工程图层、下钻车站及区间，并打印或导出正式 PDF。设计编辑继续使用七阶段草稿工作台。
- AP 布点工程预览区分接口异常和工程计算结果。历史工程资料按可核验里程绘制正线与辅助线路，待复核断链在图中标明。
- 保存 AP 草稿备注时保留无关点位的区间关系。辅助线路工程图完整显示边界长名称，并标明缺少工程端点资料的源表范围。

- 设备管理与设备档案统一为深色响应式工作台；档案支持字段级单台维护、跨页选择、批量预览、部分失败与失败项重试。
- 工程关联继续使用组织结构稳定 ID 和现有关系仓储，新增不可变逐设备审计、revision 冲突防护及标准 Export Job / Artifact 结果导出。
- 设备删除改为经确认令牌保护的事务物理删除，保留历史任务、日志、配置备份和审计快照，并在多窗口同步库存变化。
- 控制台入口统一使用现有应用标签机制新建并激活设备会话；精简终端工具栏与二级导航浮层。
- 将本地受管文件和设备文件下载收口到统一文件管理，远程目录在左、本地目录在右，保留旧路由兼容和现有只读 SFTP 安全边界。

## v1.5.21 - 2026-12-02

- 统一设备工作台秩序，保留设备档案分组、分页和按 UUID 关联，增加可调详情栏和按选择显示的批量操作。
- 整合系统级光衰告警阈值、FIT-AP 只读任务与桌面终端退出清理。
- 合入 Ground 心跳时间轴、恢复和历史完整性改进，以及 MESH 原始解析与查询取消修复。

## v1.5.20 - 2026-11-30

- 设备档案与设备管理共用分组和计数，支持组内搜索、服务端分页与排序，按 UUID 打开档案并恢复列表状态。
- 新增 Windows 本地时间计划重启和手动重启。新配置默认关闭，预设 03:00。重启等待后台服务有序退出，Ground 排空失败或新增 Syslog 丢弃时阻止自动重启。
- 改进设备配置采集的超时和取消处理，限制批量设备任务的并发派发，并优化 Ground 历史导出排序。
- 修复路由缓存及表格探测造成的旧页面节点保留。改进任务、AC、本地文件和配置快照的加载与错误恢复。

## R5.0.5.2 Heartbeat 状态修复 - 2026-11-22

- 修复历史 Heartbeat 回放使用丢包优先下采样导致成功样本被大量丢弃、图表几乎全红的问题；24 小时窗口保留全部真实样本。
- Heartbeat 通断状态以原始 `ok` 结果为准，独立于 RTT；增加主备成功/失败/未知统计、连通率和原始结果 Tooltip。
- `hzdt-09` 真实窗口核对：主地址 3,144 条（成功 2,289、失败 855），备用地址 3,404 条（成功 2,342、失败 1,062）。

## R5.0.5.2 - 2026-11-22（RSSI 与主线整合收口）

### MESH 主链路 RSSI

- 修正 `MESH_ACTIVELINK_SWITCH` 的切出/切入 RSSI 语义：`from` 保存切出 RSSI，`to` 保存切入 RSSI；Peer AP 主用区间按相邻、MAC 连续的真实事件构建。
- 表格和 Tooltip 分列展示切出 RSSI、切入 RSSI；缺失后续证据或缺失字段时保持无记录，不补造区间和数值。

### 分支与验收

- 七个指定主题分支的有效提交均已在 `main`，原始提交历史和可恢复 Bundle 保留；已安全回收本地已完成主题分支及对应 Worktree。
- R5.0.5.2 定向 Python/Renderer 测试、Renderer build、Electron typecheck 和 diff-check 通过；真实 Electron 深层 GUI 验收仍保持 `NOT_VERIFIED`。

## v1.5.19 - 2026-11-24

### 2026-11-28 地面无人值守启动性能

- 修复 Electron 启动和 Renderer 当前局点状态读取完整局点详情时递归统计局点目录的问题；新增轻量运行上下文查询，保留设置页完整详情能力。
- 增加仅在启动性能采样时启用的 Electron Main/Renderer 分阶段计时，记录阶段边界、耗时和关联 API/IPC。
- HZL9/HZL10 隔离数据副本上的暖缓存新进程启动各重复五次；HZL10 交互时间 P50 为 5.12 秒，较 Phase 2 报告的 16.40 秒下降。空 DataRoot、SQLite 冷缓存、六小时混合长稳和正式安装制品尚未验收。

### 设备管理界面优化与功能整合

- 批量设置厂商、产品大类和设备子类；三个字段可独立提交，混合值显示为“多个值”，每台设备独立返回成功或失败原因，非法 SmartHub 组合不会写入。
- 合并设备页“测试连接”和“健康检查”为单一入口：逐台连接成功后才执行既有只读健康检查；支持进度、取消和超时边界，结果不进入 Job Center 任务、通知或任务记录。
- 设备筛选改为统一防抖自动查询，覆盖关键词、分类、连接状态、高级筛选、排序和重置，并保留请求代次保护，避免旧响应覆盖新结果。
- 精简右键菜单，保留设备业务操作并增加操作列快速打开内置控制台；设备管理路由启用 KeepAlive，页面筛选、分页、选择和控制台会话状态在页面切换时保持。
- 隐藏左侧导航滚动条视觉层但保留滚轮、触摸、键盘和可访问滚动；保持暗色密集布局和 1920×1080/2K 下无横向溢出目标。

### 验证边界

- 本轮不新增数据库 Schema、Migration 或设备命令；批量分类只更新既有设备厂商/业务角色投影，保留设备 UUID、凭据、Site、分组和历史数据。
- Renderer 全量测试与生产构建通过；真实设备连接、健康检查、Electron 深层 GUI、Windows Installer/Portable 和现场验收仍需独立验证。

## v1.5.18 - 2026-11-23

### 分支遗漏收口（2026-11-24）

- 将配置采集中心和命令参考恢复为独立导航入口；历史 `/logs?tab=command-reference` 地址安全重定向到独立命令参考页面，并保留其他查询参数和 Hash。
- AC 配置写任务与设备 SFTP 启用任务共享设备级写资源锁，避免同一设备上的自动化写操作并发执行；交互式控制台、SFTP 文件传输和 Netmiko 自动化仍保持职责隔离。
- 本轮不新增数据库 Schema、Migration 或设备命令，不升级产品版本；正式 Installer/Portable 仍对应既有构建 Commit。

### 设备管理

- 补齐厂商、产品大类、设备子类与业务角色的统一分类目录；新增和编辑使用三级级联，并保留既有设备角色、Site、分组和凭据契约。
- 设备列表增加分类筛选、分组总数、已采集型号和服务端分页联动；CSV 导入导出、SecureCRT 导出及连接状态筛选使用同一分类投影。
- 增加基于既有只读 `device.inventory.collect` Profile 的设备健康检查任务；未知能力明确返回不支持，不新增设备命令或数据库 Schema。

### 设备控制台

- 人工 SSH/Telnet 使用独立交互会话；同一设备可打开多个独立终端及独立窗口，不设置软件会话数量上限。
- 跨业务页面保留终端实例、输入输出、分屏和录制状态；SFTP 文件管理使用独立连接及传输队列。
- 自动会话录制支持文本 LOG 与 ZIP 归档；保留独立手动日志、快捷按钮和批量命令发送。
- 移除命令发送详情按钮及弹窗，改用简洁发送状态提示；保留命令预览、发送间隔、原始 CR/LF 和各目标独立发送。
- 修复同时勾选设备和指定终端时发送范围被扩大到同设备其他会话的问题，显式选择的 Session ID 优先。

### 验证边界

- 上述控制台交互已具备隔离 SSH/Telnet/SFTP 与真实 Electron 验证证据；不代表已完成 H3C 现场兼容、Windows 安装或长时运行验收。
- 本版本发布 Gate 与制品状态以 v1.5.18 发布报告为准，未通过前不宣称正式发布完成。

## v1.5.17 - 2026-11-21（代码复审候选）

### 全代码复审与交付

- 完成 Backend、Renderer、Electron、存储、网络设备、任务中心、导入导出和 Windows 打包链路的模块化复审，并保留可复核的功能矩阵、缺陷登记和安全/兼容性报告。
- 未发现需要在本轮引入的已确认 P0/P1 业务缺陷；上一版本的真实设备、真实 GUI、Windows 10 和长稳验收仍保持 PARTIAL。
- 统一当前产品版本为 1.5.17；保留历史 v1.5.16 及更早版本记录，不改写历史验收结论。
- 本地交付包仅包含 Full Installer、Full Portable 及其说明和校验清单；本版本不自动 Push、打 Tag 或创建 GitHub Release。

## v1.5.16 - 2026-11-19（现场候选）

### SQL 读取与历史归档

- 共享设备库存快照，减少 Heartbeat、Syslog、Quick Ping 等业务的重复读取；Job Center 批量读取任务结果，减少 N+1 查询。
- 优化 AC、FIT-AP、Mesh-Link、ARP 和历史归档的查询；历史归档支持可选 Cursor 深分页，保留原 OFFSET 接口、Site 隔离和导出顺序。
- 修复 Cursor 在 NULL 与空字符串时间戳处的排序分组差异，避免分页遗漏或重复。

### Syslog 写入可靠性

- 修复 Raw File 异步登记与 Projection Checkpoint 的时序竞态，失败时保留待处理批次并支持幂等恢复。
- 增加默认关闭的事务和队列观测，避免无变化的 Checkpoint 状态 UPDATE；隔离压力测试中消除了登记延迟触发的重复回滚。
- 400 MR 隔离五轮测试共接收并保留 4,000 条 Raw/投影事件，未发现丢弃、缺失、投影错误或 SQLite 锁错误；真实 UDP 丢包、进程强杀和现场长稳仍未验证。

### 交付边界

- 保留现有数据库 Schema、数据根策略和 Full Installer / Full Portable 交付方式。此版本为现场验证候选，不代表完成真实 Windows 安装、升级、卸载或现场设备验收。

## v1.5.15 - 2026-11-16（现场候选）

### 现场故障修复与安全收尾

- 收口地面无人值守的 Quick Ping、Heartbeat、Syslog、ARP 身份、Mesh-Link、Job Center 和 H3C V5 AP 兼容链路。
- AP 静态台账继续保持 LLDP 原始证据、精确身份确认、AC-only、待确认和冲突边界，不覆盖人工确认关系。
- Job Center 详情与日志读取复用任务权威索引，减少重复存在性查询；保留旧数据兼容回退路径。
- `dev:codex`、Smoke、Installer 与 Portable 构建均使用隔离数据根，持久化数据根不可用时 fail closed。
- 正式交付范围为 Full Installer 与 Full Portable；本版本为 `FIELD_VALIDATION_CANDIDATE`，真实现场 GUI、设备和长稳验收仍需单独完成。

### PR #116 分支审计与回归测试补齐（2026-11-16）

- v1.5.15 分支审计后，通过 PR #116 将遗漏的 Ground 回归测试补入 `main`；该补充只修改测试代码，不改变业务运行逻辑、数据库 Schema 或产品版本。
- 增强 Syslog 人工 JOIN 的 Heartbeat 在线状态门禁，以及 Heartbeat MR 上下文菜单 JOIN/EXIT 状态回归。
- 补齐 Quick Ping 丢包事件默认折叠、取消目标后以新任务重启并保留历史、旧版无时区 fping 时间戳兼容的测试。
- 最新代码与重新构建的制品须以实际最终 `main` Commit 为准；此前 `3504bb40` 双包继续保留为历史候选，不得覆盖或误标为最新构建。

## v1.5.14 - 2026-11-14

### 正式维护与双包交付

- 本版本是 Agent 体系退役后的正式维护与打包版本，不再包含独立 Windows Go Agent。
- Agent 管理页面、相关 API/WebSocket、远程执行及专用构建发布链路已经退役；Online MR 和 Traffic 保留现有非 Agent 能力。
- 保留轨旁 AP、AC/FIT-AP、LLDP、交换机接口匹配、Rx/Tx 实际光衰、历史记录、筛选和 Excel 导出能力。
- 保留地面无人值守 Syslog、Heartbeat、PositionEngine，以及既有数据导入、数据库兼容和历史归档边界。
- 历史 `switch_interface_assets` AC 光衰候选不纳入正式产品，不恢复、不移植，也不生成没有采集事实的光衰数据。
- 正式交付仅提供 Full Installer 和 Full Portable；本次完成版本同步、源码/包级门禁、定向与回归测试、双包构建、完整性检查和 SHA-256 归档。
- 自动化构建与包级 Smoke 不替代真实 Windows 安装、升级、卸载、Server 2016 和现场设备人工验收；上述现场验收仍待执行。

## v1.5.13 - 2026-11-10（Agent 退役与本地执行收口）

### Agent 体系退役

- 删除独立 Windows Go Agent、Agent 管理页、Agent REST/WebSocket、远程 Online MR/Traffic 执行、包同步/导入、Job Center Agent handler 及对应构建/发布入口。
- Online MR 与 Traffic 当前只创建本机执行记录；旧 `executor=AGENT` 字段和历史任务仅保留数据库兼容读取，不再恢复、轮询或生成新的远端任务。
- 旧 AC 光衰 `switch_interface_assets` 候选当前 main 不存在，本轮不恢复、不移植，也不生成没有采集事实的光衰数据。

### 正式业务保护

- 保持轨旁 AP、AC/FIT-AP 关联、LLDP/交换机接口匹配、Rx/Tx 实际光衰、在线状态、历史快照、异常记录、筛选和 Excel 导出能力不变。
- 保持本地 Online MR、Traffic、Ground/Device 等正式业务链路；历史数据和旧业务数据库继续按兼容边界只读读取。

### 1080p 界面与 Full-only 交付

- 精简 Electron 外壳的重复品牌、技术副标题、底部说明和正常态 Backend 文本，让 1920×1080 下表格与图表获得更多空间。
- 版本号统一打开更新日志；旧“版本与功能交付”导航、功能矩阵 API、Customer 运行时解锁和隐藏维护操作正式退役。
- 当前正式交付统一为 Full Installer 与 Full Portable；Customer 配置和历史报告仅保留兼容/事实记录，不再作为新的发布产品输出。

### 地面无人值守、Syslog 与 AC

- Heartbeat 改为 Backend 常驻监督，支持基础资料驱动、主备 IP 聚合、跨运行历史恢复和独立配置；Heartbeat 不再依赖 Ground 页面是否打开。
- Syslog 持续接收后先保留 Raw，再批量解析和按 MR 增量归并；Position Engine 按有效事件时间处理重复、乱序、延迟和连续 AP 切换，保留历史并保护当前/上一位置。
- 收口旧 AP `MESH_LINKDOWN` 语义：非当前 AP 的有效旧链路事件仅保留诊断信息，不推进位置时间锚点，避免将已过期的 Current AP 重新标记为 Fresh。
- 补充 Raw Writer/Parser/Position Commit/UI Available 阶段时间、队列积压、EPS、重复/乱序和位置延迟指标；未知 AP 或不完整事件不会覆盖已有位置。
- AC 使用增量账本和可信快照对账，避免旧快照、延迟快照或不完整结果无条件覆盖较新的 Syslog 位置；历史归档回放和短时突发队列保护纳入本地回归。
- 完成杭州地铁 10 号线真实历史 Syslog 归档回放归档：40,290 条原始记录、39,827 条 WMESH、11,323 条主用链路切换，Current 26/26、Previous 22/22，旧 AP LINKDOWN 保护 11,486/11,486；报告与隔离机器结果可追溯，现场实时验收仍独立 pending。

### MESH 分析

- 重整 MESH 原始日志分析工作台，统一主链路监控、历史与建链记录、AP/Radio 状态、链路明细和 RSSI 分析的业务展示。
- 支持主链路时间轴联动、普通鼠标滚轮滚动页面、Shift + 滚轮缩放图表、Tooltip 双击固定/再次双击解除，以及右侧详情联动。
- 完善 MESH 报告与链路明细 Excel 导出，补充 AP 信号质量、单链路风险、双端计数器和有界缓存，减少重复计算和重复查询。

### Windows 双形态交付与数据根

- Full 源码统一提供 Windows 安装版构建入口和免安装版构建入口；免安装版以程序实际目录为路径事实源，不依赖当前工作目录。
- 免安装版默认使用程序目录下的 `data`，首次启动只初始化空目录、空数据库和无示例设备的默认局点，不生成 Demo 数据。
- 支持通过便携程序目录旁的 `portable-data-root.json` 恢复自定义数据根；切换数据根不覆盖、删除或自动迁移旧数据，配置损坏或数据根不可用时 fail-closed。
- 允许使用 C 盘数据根但明确推荐非系统盘；安装版与免安装版共用同一数据布局、Schema、锁和启动校验，升级程序不会重新创建已配置数据根。

### 交付机制边界

- 定制版（Customer）和旧“版本与功能交付”机制在 v1.5.13 当前产品层正式退役；新交付以统一 Full 源码、Full 安装版和 Full Portable 为唯一入口。历史配置/构建兼容代码按需保留，不代表可以重新启用 Customer。
- 本条为本地集成记录，不代表已生成正式 Release；真实 Windows 安装、升级、卸载、签名、GUI 和现场设备验收仍需独立执行。

## v1.5.12 - 2026-11-08

### 新增

- 完善无人值守每日历史归档，支持同日多次运行会话合并到一个归档包。
- 增加历史归档选择框、全选、单条删除和批量删除。
- 完善时间轴启动、停止、心跳、Ping、丢包和 Syslog 事件的时间字段展示。

### 优化

- 明确区分时间轴事件与每日历史归档的页面职责。
- 归档详情保留独立运行会话、启动/停止时间戳、数据统计和完整性状态。
- 归档重复执行按运行日期幂等更新，并保留原始数据用于失败重试。

### 修复

- 修复时间轴事件被错误显示为历史归档记录的问题。
- 修复历史归档列表缺少可用选择框的问题。
- 修复运行日期、事件时间、设备时间和接收时间混用的问题。

## v1.5.11 - 2026-10-30

### WPS 筛选、轨旁 AP 与轻量包

- 将 WPS 式多选筛选扩展到设备管理、FIT-AP、轨旁 AP、MESH、车载 MR、流量历史、配置差异、命令参考和文件管理；保持字段内 OR、字段间 AND、分页前过滤及旧单值 API 兼容。
- 轨旁 AP 支持按车站范围导出；多局点轻量包支持按所选局点导出、校验和检查及站点列设置导入恢复，不混入未选择的局点。
- 完善 AP 上线情况概览和导出统计，统一站点合计、在线状态及光衰告警口径。

### WPS 配置与列设置

- 修复关闭同步且连接地址、Webhook 与 Token 均为空时无法保存 WPS 配置的问题；含连接地址时仍执行 URL 校验。
- 支持表格列设置导入、导出、重启恢复及轻量包回环恢复。

### 轨道交通数据解析与关联

- 支持车载 MR 的 CT/CW 新命名规则及真实 AC MESH 链路数据解析，区分 Forwarding 与 Blocking 并保留 Peer/Local MAC 证据。
- 完善 FIT-AP、LLDP 与光功率数据关联，维持 AC 和稳定 AP 身份边界。

### Windows 启动与安装器

- 修复 Windows DataRoot 启动及初始化边界，保护已有目录内容并保持未知状态 fail-closed。
- 加固 NSIS 安装器目录替换、回滚、中文路径、初始化失败恢复和版本/构建身份校验。

### 稳定性修复

- 修复多选筛选参数映射与旧单值参数兼容问题，并补齐导出范围、异步筛选快照和多局点导入校验。
- 纳入 PR #102 的 P1/P2 审查修复及对应回归测试。

## v1.5.10 - 2026-10-25

### 修复

- 修复 PyCharm 开发环境在明确数据根缺少可恢复 runtime marker 时无法启动的问题；仅在既有 SiteRegistry、manifest、局点和 schema 均可验证时恢复标记，未知内容、损坏、路径越界和不兼容状态继续 fail-closed。
- 修复正式 Electron GUI 中 MESH 来源单条与批量删除被 CLI production-write 门禁阻断的问题，支持仅删除解析结果，或删除 NetConsole 管理的归档副本及关联解析结果/报告。
- 优化 MESH 批量删除任务的逐来源结果、终态汇总、互斥、失败补偿和列表统计刷新。

### FIT-AP、轨旁 AP 与 LLDP

- 统一 FIT-AP 资源与轨旁 AP 业务读取同一份 AP 侧光功率当前事实，按 AC 作用域和稳定 AP UUID/MAC 精确关联，避免有效 Rx/Tx 在业务投影中丢失、串用或被旧值覆盖。
- 兼容 H3C `GigabitEthernet`、`Ten-GigabitEthernet` 多端口光模块诊断输出、不同温度标题、负数光功率和无模块端口；无模块端口不会覆盖其他接口的有效结果，Rx/Tx 位置保持一致。
- 修复 FIT-AP 地址表 MAC 被空连接记录覆盖的问题，并补齐 FIT-AP 详情当前 LLDP 行缺少 AP MAC 时按同一 AC 和 AP UUID 只读恢复身份关系的问题；不使用名称模糊匹配或跨 AC 回退。

### 启动环境与数据保护

- 修复 PyCharm 开发环境启动时可验证 runtime marker 缺失恢复；保护既有 SiteRegistry、manifest、schema 与业务数据，正式环境保持数据根隔离和 fail-closed。

### Windows 安装与启动

- 修复 Windows 10 安装器 Backend 数据根初始化失败、clean-install 过早导入 Backend API、DataRoot 诊断、NSIS 阶段错误记录、Registry 写入回读检查及部分初始化失败后的安全恢复。
- 改善 Electron 数据根缺失时的中文错误提示。

### 数据库恢复安全

- PR #94 已合并：加入 Startup Recovery Authority、journal 恢复授权、生产数据库异常恢复、MESH Parsed 恢复、fail-closed 约束、恢复补偿和一致性校验。
- 生产候选制品、rollback owner、artifact digest、staging 路径和恢复终态均受显式授权与校验保护；不确定状态阻断启动。

### 安全与稳定性

- 保留会话鉴权、二次确认、revision/hash/plan digest 校验、路径边界、事务、审计和维护 CLI 的独立安全门禁。
- 仅允许删除 NetConsole 管理的归档副本，不触碰用户外部原始文件；开发与正式数据根继续隔离。

### 面向授权设备的 SSH Host Key Manager

- 新增设备绑定的 `host_keys.sqlite` Schema、当前指纹、历史指纹、变更事件、`AUTO_UPDATE`/`STRICT` 策略和 pending/effective 生效状态；首次信任只在 SSH 连接成功后落为当前记录。
- 现有 Paramiko/Netmiko 适配器继续复用 managed `known_hosts` 兼容缓存；已登记设备连接通过 Host Key Manager，失败、取消、不支持算法、未授权目标和并发变化均 fail-closed 并保留审计。
- `AUTO_UPDATE` 明确不等同于独立身份验证；真实设备、Windows GUI 和现场 Host Key 轮换验收仍需单独验证。

### 验证边界

- 用户已确认本轮人工完整验收通过；此前 v1.5.9 Full/Customer 候选包及其构建身份保持原状，本版本未重新打包。
- PR #95 已合并并纳入本版本；PR #94 已合并；最终 main 已重新执行启动恢复、生产维护与 MESH 消费者定向回归及 GitHub CI。
- 本版本的 FIT-AP、轨旁 AP 和 LLDP 修复已在杭州地铁 10 号线开发数据及 Electron 页面完成本地验证；现场实时设备采集仍需现场网络、授权和验收窗口，不能由本地验证替代。

### 历史分支归档

- 本轮审计并归档 7 条 Legacy 开发分支：HTTP/DB/AC Authority、AC Web 计划调查与 Dry-Run、Production Write Authority 审计，以及 Field Diagnostic、Storage I/O、UDP Syslog Reliable Spool 历史实现。
- 已由当前主线等价覆盖的能力继续以主线实现为准；历史分支的独立 Git Bundle 和补丁已完成恢复校验，但这些分支没有作为本轮新增代码合并到 v1.5.10，也不代表额外的已发布功能。

### 人工验收记录

- `WINDOWS_10_1909=PASS_USER_CONFIRMED`；`WINDOWS_10_20H2=PASS_USER_CONFIRMED`。
- `FULL_EDITION=PASS_USER_CONFIRMED`；`CUSTOMER_EDITION=PASS_USER_CONFIRMED`。
- `INSTALLATION_GUI=PASS_USER_CONFIRMED`；`UNINSTALLATION_GUI=PASS_USER_CONFIRMED`；`UPGRADE_GUI=PASS_USER_CONFIRMED`。
- `REAL_DEVICE_ACCEPTANCE=PASS_USER_CONFIRMED`；`PRODUCTION_DATA_ACCEPTANCE=PASS_USER_CONFIRMED`。
- 以上为用户确认的人工结果；本版本不编造自动化设备日志、截图或安装包 SHA-256，真实数据未由本任务修改。

## v1.5.9 - 2026-10-13

### SFTP 下载与 MESH 导入解耦

- 车载 MR 的 SFTP 下载在大小/SHA-256 校验和原子落盘后立即完成；MESH 登记、解析和派生库维护改由独立
  `file_management_mesh_import` Task 执行，不再占用后续 SFTP 下载的单并发队列槽位。
- MESH 导入失败、取消、重试、重复触发和重启恢复均保留已完成 raw 文件及下载父任务 `COMPLETED` 终态；分析状态
  通过结构化结果回写，重试只重新提交导入子任务，不重新连接设备或下载。

### SSH Relay、Host Key 与 SFTP 自动恢复

- SSH Host Key 统一使用 managed known_hosts：UNKNOWN 自动登记，MATCH 正常继续，MISMATCH 按精确 host:port 原子替换并继续原操作；正常变化不再导致 `TARGET_HOSTKEY_CHANGED` 业务失败。
- SSH Relay 支持自动启动、Backend 重启自动恢复、局点切换自动重绑、配置 revision 自动重连、25 秒 keepalive，以及 stale Jump Transport 自动重建并仅重试一次。
- 当前局点启用 Site Relay 时，Backend CLI、AC、FIT-AP、LLDP、Optical、Trackside、轨道交通、FileTransfer/SFTP 统一使用 Site Jump → direct-tcpip → target；Relay 优先于 legacy per-device tunnel，关闭时继续兼容 direct / backup / tunnel1 / tunnel2，不进行双层 Jump 嵌套。
- 文件管理前台与后台下载统一使用 canonical Site Relay 身份；Relay 开启时浏览、SFTP 下载、重试和 SCP fallback 均忽略 device tunnel，并记录不含敏感信息的 `FILE_TRANSFER_ROUTE_SELECTED` 路由审计。
- Jump Host 与 Target Host Key 均自动登记/替换；系统设置保留“重新获取指纹”和“删除指纹”用于现场排障，但不作为正常连接前置步骤。
- SFTP subsystem 未开启时，对已确认支持的 H3C Comware V7/V9 自动提交 `device.sftp.enable`，成功后自动 reconnect，用户无需再次点击连接。
- H3C WX3540X / Comware V9 的 SFTP 自动开启已经经过真实设备验证 PASS；Site SSH Relay 真实 Jump Host 当前为 `PENDING_NO_ENV`，不是产品失败。
- WinSCP Site Relay=`NOT_COMPLETED`；SecureCRT / Xshell / PuTTY=`OUT_OF_SCOPE`；独立 Agent Site Relay=`OUT_OF_SCOPE`。本次合并暂不重新打包。

### 当前真实设备与人工验收状态

- 当前能力矩阵见 [真实设备能力矩阵](./development/REAL_DEVICE_CAPABILITY_MATRIX_20260920.md)。正式值按能力、设备型号、Release 和现场范围拆分，不把自动化结果外推为全产品 PASS。
- HZ10 最终现场口径为 `HZ10_FIELD_VALIDATION=PASS`、`HZ10_PRODUCTION_ACCEPTED=YES`；Stage 4 的 FIT-AP 为 `874/627/0/247`，247 条为 `connection_incomplete` 结构化跳过。
- `MANUAL_GUI_ACCEPTANCE=PASS` 仅表示已有人工 GUI/安装启动运行证据；真实页面截图的完整尺寸/缩放/主题/中英文矩阵仍为 `FULL_VISUAL_MATRIX=PENDING`。
- 安装器的安装启动与运行已有人工证据，但修复、升级、卸载的完整生命周期仍独立 pending；不得用 GUI PASS 替代生命周期 PASS。

### 版本递增与正式发布

- 将 NetConsole 产品版本从 v1.5.8 递增至 v1.5.9；Full 与 Customer Windows 安装包均从合并后的主线构建并保持统一版本身份。
- 延续已合入主线的安装、升级、清洁安装、局点启动与数据根保护；本版本不新增数据库结构、不迁移或删除业务数据。
- 发布制品继续分别记录构建身份、SHA-256 和 `published` 状态；自动化打包通过不等同于真实 Windows GUI 验收或公开发布完成。

## v1.5.8 - 2026-09-13

### H3C Comware V7/V9 Capability 完成收口与杭州地铁10号线真实验收

- 完成 H3C Comware V7/V9 capability：先执行版本事实探测，再选择 AC、FIT-AP、LLDP、BSSID 和设备详情只读命令；未知 major 不默认 V7，Huawei、ZTE 和无 vendor 上下文不会误命中 H3C Profile。
- AC Query Service 保持 `sqlite3.Row`、`dict` 及缺字段的兼容语义；`DevicePlatformFactsDTO.software_release` 契约贯通设备详情、兼容性和采集链路；H3C command reference 与 Resolver、Adapter、Parser、Collection、Compatibility、AC 回归测试同步完成。
- 杭州地铁10号线 `hzl10` 真实设备 `251-无线控制器-主`（`WX3540X`，Comware `9.1.081 / R1615P01`）识别为 V9，命中 `h3c_comware_v9_wireless_controller`；SSH/bootstrap、AC、Device Detail、FIT-AP、LLDP、BSSID、连接记录、只读 API、GUI 查看/刷新和正常重启恢复均 PASS，V7 回归 PASS。
- 既有自动化门禁：Python `4868 passed, 2 skipped`；Renderer `1301 passed`；Electron `298 passed`；Architecture `12/12`；`NEW_FAILURES=0`。
- Production rollback、storage registry、Production GC、Task Lifecycle 及相关维护门禁保持 `OUT_OF_SCOPE`，本功能未修改其代码、数据或失败隔离逻辑。

### v1.5.8 正式打包记录

- 修复 v1.5.8 安装包运行时更新日志资源漂移：`docs/CHANGELOG.md` 作为唯一人工维护源，构建时自动生成 `src/netconsole/docs/changelog.md`/包内资源，并由 API、Renderer 和包内 smoke 校验版本去重、顺序与内容一致性。
- 原发布准备提交：`0f94605dcbbd171491432944b6564895359e249c`；对应 `build-0-0f94605d` Full/Customer 制品已标记 `SUPERSEDED`，原文件保留且不得作为当前候选。
- v1.5.8 修复后重新生成 Full/Customer 候选；构建、版本/commit identity、`packaged_dirty=false`、NOTICE、SBOM、NSIS 解包、SHA-256、runtime changelog API 和 Full/Customer edition contract 均通过，`published=false`，未创建 tag 或 GitHub Release。
- Full / Customer 正式候选包已完成人工 Windows 安装验收，GUI 启动/运行验收通过，`v1.5.8 Installer Acceptance=PASS`；最终候选 SHA-256 与构建时记录保持不变，`Release Status=READY_FOR_RELEASE`。构建摘要和 manifest 保留构建时的 `PENDING` 原始事实，不改写历史构建记录。
- Production rollback、storage registry、Production GC、Task Lifecycle 及相关维护失败保持隔离并明确为 `OUT_OF_SCOPE`，本次发布准备未修改 Production 数据。

## v1.5.7 - 2026-09-13

### Task Lifecycle、Task Event Retention、Ground 与 SQLite

- 收口 Task Center 当前/近期任务模型、`site_import` task authority、Task Detail、终态轮询、Operational Cleanup、Tombstone 与 Cleanup DTO contract。
- 完成 Task Event Retention：默认 7 天，支持 3 / 7 / 14 / 30 天，仅清理终态任务 `task_events`；活动任务、Online MR、Ground、Task summary、Result、Artifact、Log Center 和业务数据继续保护。
- 修复局点切换后 Ground 使用旧 site context 的问题；宁波10号线 → 宁波12号线、宁波12号线 → 宁波10号线及 reload/restart 验证通过。
- 修复 SQLite compatibility trigger 检查的幂等性，避免普通启动无条件 DDL 和无意义 WAL checkpoint 主文件重写。

### 验证

- Python：4868 passed，2 skipped；Renderer：1301 passed；Electron：298 passed；Architecture：12/12 PASS。
- `NEW_FAILURES=0`，Full Gate PASS。

## v1.5.6 - 2026-09-13

### Task Lifecycle、Ground 与 SQLite 最终收口

- 收口 Task Center 当前/近期任务模型、`site_import` 切换局点后的 task authority、终态任务轮询、Task Detail 跨局点访问、从列表移除和 Operational Cleanup。
- 完成 Tombstone Contract、Cleanup DTO contract 及 Log / Artifact / Business Data 数据边界保护；普通 Task Lifecycle 不依赖 Production maintenance、rollback owner 或 Production gate。
- 完成 Task Event Retention 真实数据验证：默认保留 7 天，支持 3 / 7 / 14 / 30 天，仅清理终态任务的运行事件；活动任务、Online MR、Ground、Task summary、Result、Artifact、Log Center 和业务数据继续保护。
- 修复全局局点切换后 Ground 页面与 API 沿用旧局点的问题；宁波10号线 → 宁波12号线、宁波12号线 → 宁波10号线及重载验证通过。
- 修复 `tasks.db` 旧兼容检查每次无条件重建 trigger 导致的无意义 WAL DDL；兼容检查改为幂等语义比较，正常启动不再重复写入。

### 最终验证

- Python：4868 passed，2 skipped；Renderer：1301 passed；Electron：298 passed；Architecture：12/12 PASS。
- Full Gate PASS，`NEW_FAILURES=0`。

### 主线治理与工程质量

- 完成全部本地、GitHub、NAS、worktree 与 recovery 分支的逐项 Git 审计，只将仍缺失的功能语义适配到最新主线；已合入、补丁等价和受保护分支均未盲目回灌。
- 正式收录 E3 SSH 连接路径的长期离线契约与历史根因证据，保留首次真实设备复验失败的原始结论，不把离线测试冒充真实设备通过。
- 清零 Python、Architecture、Ruff 与版本策略的已知基线债务，并修正活动文档命名，使正式全量门禁恢复为零容忍。

### Ground、存储与现场诊断

- Ground Syslog 增加内存队列到受管磁盘 spool 的可靠落盘、重启恢复、容量保护与归档隔离，保持 Raw 先于解析和 SQLite 投影提交。
- 根据当前数据根所在卷选择保守或高速存储策略，统一 Raw 刷新、耐久同步和数据库批处理参数；识别失败时安全回退保守策略。
- 新增受管现场诊断包：只读采集当前局点和当前数据卷的有界证据，经 Task Center、Artifact 与用户另存流程导出；Raw 内容默认不采集，须用户明确选择。

## v1.5.5 - 2026-09-09

### v1.5.5 SSH Relay 人工验收收口与 Production 包

- 新增局点级 SSH Relay / Jump Host：局点默认关闭，人工启用后，内部设备 SSH/Telnet 连接统一经过 `DeviceSSHConnectionFactory`，Relay 使用 Jump 的 SSH `direct-tcpip`。
- 设备管理、AC、车站交换机、轨旁 AP、FIT-AP、Optical 和 LLDP 等内部 SSH 路径统一复用站点 Relay；Jump 与目标设备凭据隔离，连接阶段错误分类和 Target Host Key/Authentication 处理完善。
- 核心现场人工验收已确认 PASS：Windows 安装运行、局点 SSH Relay、AC over Relay、车站交换机 over Relay、轨旁 AP over Relay 和轨旁光衰采集；Ping/ICMP、SNMP/UDP 不属于 SSH Relay 范围。
- 外部 SecureCRT/Xshell/PuTTY 终端和独立 Windows Agent 未纳入本次人工验收范围，继续单独标记为 NOT VERIFIED。
- Site SSH Relay Jump Host 改用受控 `AUTO_REPLACE`：首次自动登记，变化仅原子替换当前 host:port 并记录旧/新指纹；保存设置、Backend 启动和局点切换自动恢复 Relay，目标设备与 SFTP 的严格主机密钥策略不变。

### 局点级 SSH Relay 现场诊断与 FIT-AP 传输路径

- Target SSH 经 Jump 建连增加阶段化诊断、目标主机密钥受控 TOFU、主机密钥变更拒绝和目标认证失败收口；Jump 与 Target 主机密钥、账号凭据保持隔离，密码不写入日志。
- 轨旁 AP 车站交换机和 FIT-AP Optical 既有 Telnet 目标统一进入 `DeviceSSHConnectionFactory`；Relay 开启时直接使用 Jump 的 direct-tcpip Channel，Relay 关闭时保持 Direct，不创建每设备 localhost 端口映射。
- 保留 H3C 既有最小 `ssh-rsa` 兼容回退，不修改 AP 身份、轨旁业务规则、命令、解析器、光衰阈值或默认并发。

### AP 光衰业务状态统一

- 统一当前有效 AP Rx 的用户可见状态：Rx < -13.90 dBm 显示“光衰大”，Rx >= -13.90 dBm 显示“正常”。
- FIT-AP 光衰筛选统一为“正常 / 光衰大 / 无数据”，移除“偏低关注 / 一般告警 / 严重告警”等容易产生歧义的业务展示；设备原始告警等级仍保留用于诊断。

### 轨旁 AP 业务统计与数据边界

- 修复普通列表、仅业务光衰异常筛选和顶部统计的口径不一致，DETAIL / FILTER / SUMMARY 统一使用 Backend canonical optical authority。
- 仅当前有效采样参与 normal / abnormal 判断；stale、missing、unknown、collection_failed 不再使用历史 Rx 冒充当前异常，no_module、unsupported、not_applicable 等既有语义继续保留。
- 修复已有可信 AP/FIT 与当前 LLDP MATCHED 时因 identity unresolved 被错误排除的问题，并保持 raw module unknown 不否决已规范化的业务状态。

### Renderer 与概览展示

- 轨旁 AP 业务 Renderer 不再根据 Rx 二次计算 business abnormal，改为由 Backend canonical status 驱动 presentation，避免 DETAIL、FILTER、SUMMARY 再次分裂。
- AP 上线情况概览页面、Excel 导出和 WPS 云文档统一使用两行表头“已上线AP / 光衰问题数”，实际写入换行符并保持居中、自动换行和完整行高；统计字段和统计逻辑不变。

### Windows 托盘局点同步与重启

- 托盘当前局点和快速切换菜单改为每次从 Backend 读取，按稳定 `site_id` 判断当前项；Backend 离线或状态无效时 fail-closed，不复用旧局点快照。
- 系统设置、托盘快速切换和数据包导入后的自动切换共用同一局点切换协调器，成功后同步 Renderer 与托盘，失败时保留原状态。
- 新增托盘“重启软件”入口，受控保存当前局点、数据根和运行模式后执行真实 Electron relaunch；重启完成后重新从 Backend 恢复局点状态。
- 增加托盘 site_id 启动诊断和 Windows GUI 交互验收记录，已完成 Backend、Renderer、Tray 当前局点同步验收。

### 回归验证

- 轨旁 AP 已完成真实 WPS 云文档现场同步验收；页面、Excel、WPS 云文档数值保持一致。Python 相关测试、Renderer 测试、`vue-tsc`、Ruff 和 `git diff --check` 通过。

### 2026-09-03 设备管理与运行时收口

### 修复

- 修复局点切换时 Renderer、系统设置卡片和顶部当前局点指示器上下文分裂的问题；切换结果现在统一以稳定 `site_id`、显示名称和 revision 提交，旧物理目录指针同步更新，失败回滚及快速连续切换不会提前显示目标局点。
- 修复当前局点轻量包导出对历史中文目录误把稳定 ID 当物理路径、导致 `unable to open database file` 的问题；导出 Worker 冻结目标局点并通过 Registry 解析源库，使用只读 SQLite 校验和 Backup API 快照后再生成 ZIP，缺失源库不再自动创建空库。
- 修复 MESH RSSI 主用链路全量采样悬停时仅显示时间和 RSSI 的问题；补齐同一链路区段的状态、AP/Radio、MAC、RSSI、LinkCnt、站点/区间、持续时间及空口负载信息，并避免跨 AP 切换边界误取上下文。
- 精简 MESH RSSI 对比页状态栏，移除误导性的当前 PeerMac、当前 AP、独立 Radio 和 Overlay LOD 技术徽标；保留业务统计、Payload 及后端 LOD/response_budget 逻辑。
- 修复 Production 模式下 GUI 普通维护请求被全局写保护错误拦截的问题；CLI 显式 Production 写授权仍保留，当前局点、运行任务、精确确认、事务回滚和可恢复删除等业务保护继续生效。
- 修复 Task Center 清理、非当前 Demo 删除/重建及 MESH 来源导入、AP Identity 刷新、重解析和解析/原始来源删除在 Production GUI 场景下的业务闭环；只读 preflight 不再为缺失任务库创建空 `tasks.db`。

### 新增

- 新增 MESH 当前来源的原始链路 Excel 导出，接入统一 Export Process 与 Task Center；导出绑定当前 Source，并保留持久化数值 `0`、`NULL` 和原始来源字段。
- 收口轻量包与完整迁移包的数据包契约：两者统一使用 v4 manifest、SHA-256、ZIP 安全校验和“导入数据包”入口；轻量包保留当前局点基础数据及四类业务导出，可直接恢复局点，同时省略历史、原始文件、报告、缓存、临时和备份内容。

### 设备管理与采集范围

- 新增设备管理页按局点隔离的筛选、分组、厂商/类型/状态、项目阶段、当前调试范围、排序和分页状态恢复；局点切换后恢复查询条件，选中项和编辑态不持久化。
- 修复设备管理默认排序：完整筛选结果在分页前按 `COCC > BOCC > 车站 > 车载-MR > 车载-SW > 其他 > 未分组` 排列，组内设备名称使用数字自然排序；兼容历史分组别名并保留原显示名称，显式排序仍可临时覆盖默认顺序。
- 系统设置的历史数据库备份支持按稳定 `backup_id` 多选、全选当前完整结果和一次性批量删除；删除前展示数量及预计释放空间，后台只提交一个批量任务并返回逐项 `deleted/failed/skipped` 结果，部分失败保留失败项选择。
- 新建设备和空白导入字段统一默认建设阶段为一期（`phase_1`），保留已有设备及复制设备的实际分类值，历史未指定数据不自动迁移。
- 将车载 MR 统一投影为 Device → VehicleMr → Train 关系；兼容 `LCxx-MR-CT/CW`、站点列车号和历史分组别名，基础资料及列车在线/通信消费者共享同一来源，并对无法解析和重复位置生成质量问题。
- 统一“参与当前调试”的设备范围判断，收紧 AC、FIT-AP、Radio/LLDP、Optical、AP detail、device detail、Mesh/车载诊断、配置采集、导出及旧 Worker 入口；设备管理页仍可查看排除设备并执行明确的手动设备维护操作。

### H3C 兼容与任务状态

- 统一所有 H3C CLI collector 使用共享 SSH compatibility layer；正常协商确认发生 host-key 算法不兼容后，按同一规则重试 legacy `ssh-rsa`，覆盖 AC basic、FIT-AP、Radio/LLDP、Optical、AP/device detail、Mesh 相关 CLI 及车载/厂商/文件 CLI 入口。
- 为每次 SSH session 增加 collector、phase、device UUID、host、模式、attempt 和 result 结构化日志，便于定位后续 collector 的独立连接失败；MR sidecar 保持等价的独立 factory 规则。
- AC 信息已持久化但后续组件失败时保留 `persisted_components`、`failed_components`、`skipped_components` 和业务结果，支持 `PARTIAL_SUCCESS`，避免只显示无法解释的裸 `FAILED`。

### 运行时与局点切换

- 修复局点导入后的运行时上下文重新绑定和 Backend readiness 判断，新增软件重启入口并保持当前局点恢复，避免重启状态误判或导入后必须手工重启才能继续操作。

## v1.5.4 - 2026-09-02

### 修复

- 修复 MESH 原始日志刚导入完成后即被判定为 AP Identity 映射过期的问题。导入解析完成前自动收口到当前 AP Identity revision，并校验投影未改变解析事实，不再要求用户对新日志额外手工刷新。
- 保留历史日志在 AP 身份资料后续发生变化后的过期提示和手工刷新机制；AP Identity revision 在投影期间持续变化时有限重试，无法稳定则导入失败，不伪造 ready。

## v1.5.3 - 2026-09-02

### 优化

- 优化轨旁 AP 规划的排序、编辑、粘贴和校验定位，并统一正线与非正线节点的稳定顺序。
- 优化 Task Center 结果缓存与清理扫描，降低长期运行开销并保留受控的结果引用边界。
- 优化站点维护与数据维护入口，补齐空壳局点和外部引用的安全处理边界。

### 修复

- 修复轨旁 AP 光衰同步、状态展示和 Excel 导出不一致的问题，保留完整处理事件历史。
- 修复 Task Center 多局点路由、孤儿任务恢复以及清理后晚到写入可能造成的状态错乱或任务复活。
- 修复 MESH 路由缓存、原生标题导航和原始日志批量 MR 映射状态不一致的问题；明确选择 MR40-CW 后，页面校验和提交 payload 均使用对应内部 Profile，归属其他 MR 的重复内容继续 fail-safe。
- 修复 AP Identity 初始化无变化写入导致 revision 异常增长的问题。
- 修复 Ground Ping 重启前后历史分段查询的时钟边界回归，确保跨分段查询的 union、顺序和去重契约持续有效。

## v1.5.2 - 2026-09-01

### 新增

- AP 光衰处理记录升级为完整事件历史；同一 AP 的多次异常、恢复和再次异常可分别保留，并支持 AP 侧、交换机侧及双侧异常生命周期。
- 支持多 AC 独立管理：每个 AC 独立维护自己的 FIT-AP，站点级轨旁 AP 业务可聚合多个 AC 的结果。
- 完善 FIT-AP 物理身份识别，有效序列号作为强物理身份，避免多 AC 或重复采集产生重复 AP。

### 改进

- AP 上线情况概览移除“再上线数”和“再上线率”，简化站点概览并增加按轨旁 AP 业务口径统计的光衰问题数和告警状态。
- 新增 AP 上线检测统一依据 AC 未认证 AP 列表，避免普通上线或重连被误判为新增 AP。
- 优化轨旁 AP Excel 导出：光衰问题数大于零的概览单元格使用浅红提示，主业务表移除识别诊断列，AP 光衰处理记录改为导出完整事件历史。

### 修复

- 修复工作区从设备管理等页面直接进入 MR 原始 MESH 时缓存组件身份错配，避免标签和标题已切换但内容仍停留在旧页面；保留既有 KeepAlive，并在路由组件身份变化时重建对应缓存包装器。
- 修复开发模式下数据根和运行模式拼接后的原生窗口标题超过 Electron Bridge 长度契约、进而阻断 MESH 路由导航的问题；标题仍保留页面名称并限制在桥接契约范围内。
- 修复 MESH 原始日志导入中批量选择车载 MR 后仍保留旧自动映射的问题；选定 MR 会按精确关联同步/复用内部 Profile，直接 `.log.gz` 文件和三文件批次均使用同一有效映射提交，已归属其他 MR 的重复内容继续保持冲突保护。
- 修复 FIT-AP 采集失败时错误更新或清空 Current 的问题；只有确认完整成功且确实为空时才清空 Current，并明确区分成功有数据、成功为空、失败和未采集。
- 修复多 AC 环境下 AP 序列号、APID 与物理身份作用域不一致，以及全局有效序列号重复写入的问题。
- 修复 AP 光衰处理历史被单行当前摘要覆盖、复发异常无法分别保留的问题，并补齐记录中的序列号和正式关联信息。
- 修复站点光衰问题数与轨旁 AP 业务异常总数不一致的问题；站点统计和业务页使用同一光衰判定口径。

### 数据与兼容性

- 新增 `2026.09.01.ap_optical_treatment_event_history_v1` schema migration，并提供旧光衰处理数据向事件历史模型的受控迁移能力。
- 保留 `ap_optical_treatment` 当前摘要查询模型；事件历史独立保存每个异常生命周期，升级不改变当前 AP 光衰状态的读取方式。

### 工程维护

- 完成旧外部 HistoryStore 运行时退役，当前相关数据统一使用 Current、Recent10 和既有有界历史架构；Task Center 的 TaskHistoryStore 保持不变。
- 发布与质量验证统一到本地发布门禁，GitHub Actions 不再作为发布依据。

## v1.5.1 - 2026-08-19

### 发布身份统一

- 统一 Python、Electron、Renderer、安装器和 Full/Customer 制品使用的产品版本身份。

## v1.5.0 - 2026-08-18

### 生产切换与任务持久化

- 修复生产切换后的重启恢复锁，避免恢复流程重复执行或遗留错误状态。
- 完善生产任务结果最终化回填与无效任务保护，确保任务终态和结果数据一致。
- 修复生产历史退休批次扫描，补齐数据库治理与任务存储集成的收尾路径。
- 合并数据库治理、生产维护门禁、设备历史存储 V2 与旧历史 COPY-only 迁移能力。
- 合并任务存储治理、终态结果消费者矩阵与进度事件写放大修复。
- 合并地面无人值守现场回归、Electron 打包门禁、构建身份和轨旁 AP WPS 交付修复。

## v1.4.9 - 2026-08-12

### 第二阶段 Cleanup 收尾

- 测试共享 helper/fixture 统一归档到 `tests/support/`，并同步所有消费者；本地 fping 入口明确为 `run_fping_v5_smoke.py`，不再伪装成 pytest 测试。
- 新增可执行 Local Quality Gate（`scripts.quality.local_gate`），Consumer Suite 由 Change Impact Registry 路由到唯一执行器；测试根强制隔离到 `D:/NetConsoleTestData/<run-id>`，报告写入 `.local-reports/`。
- Qt→Electron 迁移契约已关闭；`config/architecture/product_architecture.json` 固定 Electron Desktop Only 长期维护基线，历史迁移矩阵仅保留在 archive，不再参与活动 Guard。
- Documentation Guard 扩展到全部 active docs，排除 archive/investigations，并禁止阶段性文档命名；架构、命令、直接 SQL 和 Renderer 业务逻辑 Guard 的陈旧误报与缺口已收敛。
- 修复本地 Worker 在关闭或取消后的最终收口竞态，已进入终态的任务会立即退出 active 列表，避免应用退出阶段短暂残留活动任务。

### Electron Desktop Only 与数据边界

- 正式产品收敛为 Electron Desktop Only：Electron Main + Preload + `apps/desktop_renderer` 是唯一 GUI 运行形态，Renderer 继续通过 REST/WebSocket 使用 Python Backend 与原有数据层；独立 Browser Production Runtime 已退出，FastAPI、REST、WebSocket、Vite 开发联调及 Agent 内嵌 Web 等技术能力不受影响。
- 打包后的 `NetConsoleBackend.exe` 仅接受 Electron 受管启动、安装器辅助、Worker 与发布冒烟入口；独立 Server、默认 Launcher 以及仅传入 host/port 的启动方式都会被拒绝，源码开发态回环 Server 保持可用。
- v1.4.9 采用 Clean Install 验收，不承诺旧 installer 身份、旧 Renderer localStorage/IndexedDB 临时状态或旧 Browser Runtime 配置迁移；业务数据根继续独立于程序目录，本次未修改数据库 schema，也不执行 Web 数据到 Electron 数据迁移。

### Feature Registry V2 与客户版权限

- Feature Registry V2 成为唯一正式功能注册表，正式业务代码、Frontend、Backend 和 Customer/Full Profile 不再使用 `web.*` Feature ID；旧 Web Profile、旧 customer.json、Legacy Alias 和长期兼容层不进入新架构。
- Customer/Full Profile 直接按 V2 生成并保持完整 Registry ID 集合；Customer 不扩权、Full 不缩水。未保存设备表单连接测试继续仅向 Full 开放。
- 修复 Full 正式包把轨旁 AP WPS 云文档同步误判为开发能力并隐藏入口的问题；WPS 现作为 Full 正式能力交付，Customer 继续保持不交付和隐藏，Backend、Renderer 与 package smoke 使用同一 Feature ID 校验。
- Renderer 在 Feature 快照尚未加载、强制刷新以及 Full 切回 Customer 的等待阶段统一 fail-closed，避免 Full-only 菜单或按钮短暂显示；加载完成后按当前 Profile 恢复授权界面。
- Renderer 标题、侧栏文案、存储键和 CI 构建说明统一使用 Desktop Renderer 语义，不改业务页面、Router、Store、REST、WebSocket 或 Native Bridge 数据链。

### Online MR、MESH 与无人值守

- 修复 Online MR Ping 质量指标展示：RTT、丢包率、固定分析栏、Tooltip 与 Y 轴统一复用 metricId 单位契约，RTT 固定使用 `ms` 且不再被百分比上限裁剪。
- MESH 来源诊断按 INFO、WARNING、ERROR 分级；过滤的 `LinkCnt=0` 占位和无效主链快照不再计作数据告警。新增“AP 覆盖核查”，支持比较两个来源实际观测到的正线 FIT-AP 并导出五个 Sheet 的 Excel。
- MESH 导入新增磁盘/数据库一致性 preflight 和 `BROKEN_SOURCE` 生命周期记录；人工删除 Profile/raw/parsed 目录后，重新导入同一正文可恢复原 session 并重建受管目录，不要求删除历史数据库。新导入直接写入当前 schema、parser 与 Identity revision。
- 修复多来源删除并发触发 `duplicate column name: info_count`：catalog 使用 `mesh_catalog_v3_source_lifecycle` 有序事务迁移，批量删除合并为一个 `mesh_analysis_sources_delete` Job 并返回逐来源结果；页面不再提前移除未完成或失败来源。
- MESH schema、parser、derived analysis 与 Identity projection 状态拆分展示；打开来源不再自动提交身份重建，身份刷新和 parser 重解析改为两个显式维护动作。身份 remap 记录数校验改用写入后去重事实，避免原日志重复行被误报为记录数变化。
- MESH 海量图表查询新增 SQL 候选集、全局 Response Budget 和多级 LOD：点、事件、站点带、series 与 frame 共同受控，目标响应 4 MiB、16 MiB 为最终硬阈值。切换事件改为默认 100 条服务端分页和 SQL 筛选，轨旁未加载状态始终提供当前窗口加载动作，详情页取消整卡灰色遮罩。
- 无人值守深度采集接入标准 Online MR fping 契约，按 CT/CW 独立确认运行态后再开始 SSH；工具、目标或启动失败时不会误报为正常采集，完成校验要求存在非空 fping samples。
- 修复无人值守重启后的 Long Ping 目标丢失、多文件 flush 饥饿、WMESH 单 MAC 主链被显示为“无→无”以及 Crash raw 无消费者；恢复流程从持久事实重建目标并按 grace 过期，旧/新分段合并查询，Syslog 按 file/line 有界幂等重放。停止状态机增加持久 trigger/reason、原子 stop claim、旧失败恢复和深采强停终态等待，不再把应用重启或收尾卡住统一显示为“正常停止 22%”。
- 正式版本身份在 Renderer、health、Backend 日志、Electron 日志和 release manifest 中统一暴露同一 Git SHA；正式构建在最终 EXE 校验前和持久发布前重新执行 clean/HEAD/upstream 门禁，防止构建中源码变化仍被标记为 clean。
- 修复 Online MR 实时页面切换后的 MR 选择状态回退，并增强 iPerf debug 原始输出、生命周期写入、派生快照限频与 Windows 原子替换重试；快照或 callback 降级不再终止 iPerf 客户端。

## v1.4.8 - 2026-08-07

### MR 原始 MESH 日志分析

- 来源诊断按 INFO、WARNING、ERROR 分级持久化；INFO（包括被过滤的 `LinkCnt=0` 占位与无效主链快照）不再计作数据告警、不再使来源显示为 partial，也不会进入异常摘要或正式报告。历史混合 `issue_count` 保留兼容显示，重新解析后自动使用新口径。
- 新增“AP 覆盖核查”：可选择任意两个当前局点的已解析 MESH 来源，按有效 ACTIVE/STANDBY 链路与 AP Identity 归并比较正线 FIT-AP，分别呈现已连接、未连接、资料未匹配与已排除 AP。默认优先使用日志实际经过的正线范围，并支持按用户选择位置导出五个 Sheet 的 Excel；未连接仅表示未观测，不标记为 AP 故障。已 remap 的 `canonical_ap_mac` / `peer_ap_mac` 直接作为物理 AP 主键，历史结果才走只读 Peer Radio fallback；结果和 Excel 同时显示来源级/全集的物理 AP 去重及 Identity 诊断，索引未就绪会明确失败，不再伪装为大量“资料未匹配”。

### 轨道交通基础资料

- 基础资料总览、站点与区间、轨旁 AP、轨旁 AP 规划和列车与车载 MR 统一恢复为默认纯查看；用户仅在点击当前子页“解锁当前子页”后才建立该 scope 的 revision 草稿并显示维护控件，保存或放弃后回到查看态。总览现在也可在解锁后维护线路和方向参数，局点 ID、来源、更新时间和说明保持只读；revision 冲突只能刷新后重新解锁。本次未修改数据库 schema。
- 2026-08-07 本轮“轨道交通 / 基础资料”人工验收通过：根入口进入总览查看态，五个可维护子页均按当前子页独立解锁、保存和退出编辑，诊断、预览、审计与关联运行状态页保持只读。

### Electron Runtime 与导出恢复

- 修复受管 Backend 重启并切换动态端口和临时会话令牌后，顶部仍显示就绪但 Renderer 继续访问旧 Backend、导致轨旁 AP“导出表格”等请求提示连接中断的问题；Renderer 现在会原子重绑定新 Runtime，并在 Health API 可达后再显示 Online。
- 只读 GET/HEAD 在明确的 Backend 切换或短暂断线时最多自动恢复一次；创建导出任务等 POST 保持单次发送，避免响应丢失时重复创建任务。轨旁 AP 导出同时区分准备、另存为和创建任务阶段，快照 revision、Excel 内容及 Artifact 保存完整性契约保持不变。
- 2026-08-07 正式 Electron 人工验收通过：Backend 重启后无需刷新 Renderer，轨旁 AP 导出可继续完成并将 XLSX 保存到用户选择的路径。
- 修复中文局点标识写入轨旁 AP 导出快照时被 Windows 路径段校验拒绝的问题；完整快照准备改在独立 Export Worker 内执行，任务先进入 Task Center，准备或渲染失败均返回结构化错误并显示于页面。2026-08-07 现场人工验收通过杭州10、宁波12、宁波6和绍兴1四个局点的“另存为 → 创建任务 → XLSX 落盘”流程；本次未修改数据库 schema。

### 轨旁 AP 上线概览

- 2026-08-07 Electron 人工验收通过：AP 上线情况概览保留顶部全局摘要，站点表增加固定底部合计行；规划 AP、实际在线、离线和上线率直接使用 online-status API 的全局统计，合计状态和告警沿用统一口径，并与导出 XLSX 的合计一致。弹窗支持拖动、缩放，表格在尺寸变化时保持内部滚动和列对齐。

### WPS 云文档同步

- WPS 轨旁 AP 同步收敛为普通在线表格/在线文档单目标链路，配置页仅保留一个云文档目标，移除智能表格入口、适配器和部署脚本；连接地址、Webhook、脚本令牌、Binding 与同步历史继续按局点独立保存。
- 保留已验收的 `2.8.4-standard` AirScript、9 个业务 Sheet 顺序、标签色、格式镜像、冻结窗格、异步任务和远端读回协议；本次产品收敛不要求重新部署或修改远端脚本。
- 修复 AirScript `DOCUMENT_ID` 被静态写死的问题：连接探针和正式同步脚本改为无局点 ID 的模板，复制时仅从当前局点已保存 webhook 的 `/file/<document_id>/script/` 身份渲染；脚本版本和部署 ID 保持 `2.8.4-standard` 不变。配置页支持从 WPS 分享文本或 Markdown 自动提取可信 HTTPS 链接，并在文档身份不匹配时显示 `WPS_DOCUMENT_IDENTITY_MISMATCH`、预期/远端文档 ID 及全量替换建议。2026-08-10 用户验收通过。
- 自动验收覆盖 Python WPS 定向回归、Web 测试/类型检查/构建、Electron 类型检查与主进程构建；全量 Python 回归在 300 秒超时窗口内未产生失败结果，未完成项继续标记为超时而非通过。

### 数据库升级与 MESH 恢复

- 建立统一数据库升级框架，通过注册表、备份、日志、历史和 SQLite 一致性检查管理升级；系统设置可查看计划与历史、启动受控升级任务，失败时保留备份和可追溯记录。
- MESH 解析库恢复、源文件重建和派生数据维护接入统一升级与侧车路径，可识别已归档原始日志与解析库的不一致并安全修复，不删除原始日志。
- Online MR 历史会话新增 capability 驱动的解析库自动升级：终态 Session 打开后自动复用 `online_mr_parse` Job，从本地 raw 构建临时库，经完整性、metadata、raw fingerprint、业务表与投影校验后原子切换；失败保留旧兼容结果，相同缺失/损坏 raw 不重复创建任务，并保留单一回滚副本。该能力当前是 Online MR 领域内闭环，尚未声明为全局数据库升级 adapter。
- 任务中心和 MESH 时间展示统一按业务时区格式化，修复 Windows 下 UTC 时间与本地业务时间混用导致的显示偏差。

### Online MR 分析工作台

- 动态图统一为左侧固定分析信息栏和右侧纯图表区，所有动态图 Tab 在同一位置展示时间校正、当前时刻、主链路、悬停指标、切换事件和解析状态；图上 Tooltip 收敛为轻量值提示，单击锁定分析时刻，解除按钮或 `Esc` 恢复 Hover 跟随，窄窗口使用覆盖式抽屉。
- 普通与沉浸模式改用剩余 viewport、响应式网格和图表区内部滚动分配主链路、轨旁 AP 与关联指标高度；真实容器 `ResizeObserver` 驱动 ECharts resize，避免父容器变化时 X 轴或 DataZoom 被裁剪。自动升级完成只刷新当前 Session 的解析数据，并保留活动 Tab、Zoom、锁定时刻和沉浸状态。
- Online MR 动态图关闭脏矩形重绘并将 HTML Tooltip 约束在图表容器内，指标切换、Resize 和停用时主动清理悬浮层；新增项目级动态图稳定性 Skill 与架构门禁，持续检查实例释放、空值断线、ResizeObserver 和 series/DataZoom 替换策略。
- Ping 质量的 RTT、丢包率、固定分析栏、Tooltip 与 Y 轴改为复用同一 metricId 单位契约：RTT 固定为 `ms` 且不再受百分比上限裁剪，丢包率继续为 `0~100%`；Tooltip 按“时间/目标/指标”分字段显示，不再拼接 IP、数值和单位。
- 主链路与轨旁采样中的设备命令 RSSI 原始值按无单位信号值展示，切换事件中明确为物理量的字段继续保留 dBm，避免把 `47~50` 等原始值误标成正 dBm。

### 轨旁 AP 当前异常光衰

- “当前异常光衰”改为按每个 AP/交换机接口的最近一次有效光衰事实判断，数据过期不再等同于正常或无数据；本轮采集失败、超时或无光衰字段时沿用最近有效缓存，更新的正常值仍会覆盖旧异常，明确 `no_module` 和不适用型号继续过滤。
- 本地 XLSX 与 WPS 共用的 Workbook Snapshot 保留最近有效观测的真实采集时间，不伪造当前时间，也不修改现有列契约或 WPS AirScript。

### 设备导入与 AP 拓扑

- 设备导入支持保留尚未适配的厂商和型号；这类设备可进入台账与导出，但连接测试、批量采集和详细采集会以“厂商未适配”明确跳过，不会误发 H3C 命令。
- 新增以设备事实优先的 AP 拓扑解析器，统一处理 AP/Radio/BSSID 及站点关联；AC 查询、MESH 位置与报告复用同一证据顺序，歧义和缺失 RSSI 保持可诊断，不做名称模糊回退。
- 修复 AC Mesh-Link 拓扑字段为空时的兼容回退，保留有效的 MR、Peer、Radio 和链路证据，避免空字段导致拓扑误判。
- 修复 MESH 来源重建复用旧 AP 拓扑投影的问题：索引会识别拓扑投影版本过期，在受控重建后重新投影站点和区间；普通查询保持只读，不写入业务数据库。
- MESH 重映射摘要新增站点/区间的已解析数、未解析数、来源分布和拓扑告警计数；LLDP 只有稳定站点 ID 而缺少显示站名时保留可诊断告警，不猜测站点名称。
- 2026-08-07 现场人工验收通过：本次 MESH 来源重建已恢复站点投影且保留原始链路事实；未提供现场样本的其他局点不在本次结论范围内。

### 地面无人值守证据链

- Current AP 与 WMESH 主链路切换统一复用 AP Identity 的物理 AP、Radio、BSSID 和已登记 alias 精确解析；Ping 曲线从持久化 `MESH_ACTIVELINK_SWITCH` 投影独立事件标记，悬浮信息包含切换双方 AP/站点、同列车同 MR 的真实 RSSI 证据及 Syslog 来源。无匹配采样明确显示，不插值生成 RSSI。
- 深采页面不再把“符合资格”显示为“正在采集”：只有 Online MR 会话可读取且已有 Collector 原始数据写入时才显示 `RUNNING`。新增受管会话 raw/log 的 cursor 增量查看接口；窗口暂停仅暂停前端刷新，不会停止后台采集或创建新的 SSH 采集路径。
- 统一活动运行的 AP 位置、正线、Ping 与深采 Runtime Decision；AP 层 `UNKNOWN` 不再短路为非正线，已匹配且无特殊区域证据的 AP 按 `DEFAULT_MAINLINE` 纳入，车辆段、停车场、存车线和明确非主路径继续排除。列车列表和详情直接展示三类原因码/文案及决策 revision，历史资格快照保持兼容。
- AP 切换事件只读取持久化的真实 `MESH_ACTIVELINK_SWITCH`，周期 Ping 位置上下文不再制造黄线；重复 provenance 合并，真实 flap 保留并仅在图形层按秒聚合。old/new Peer 在单批 Identity revision 中补齐物理 AP、站点和区间，Peer/Radio MAC 不再冒充物理 AP MAC。
- 修复 WMESH 主链路切换只暴露新端 AP Identity 状态、导致时间轴显示“未知状态”且 Ping Tooltip 仍拼装另一套切换结果的问题；Timeline 与 Ping 现共用请求级 canonical Switch projector，批量解析 old/new 物理 AP、Radio/BSSID 与 alias，分别返回两端匹配/冲突/无端点状态及统一 revision。原始 Peer 切换事实始终保留，历史事件查询期只读补全，未命中不会猜测或丢弃事件。
- 2026-08-07 本轮 WMESH 主链路切换人工验收通过：时间轴保留原始 old/new Peer 并显示明确的双端 AP Identity 状态，Ping 曲线黄色切换标记与时间轴使用一致的旧/新 AP、站点和区间结果；本次结论仅覆盖主链路切换双端身份展示，不代表地面无人值守全部现场流程完成验收。
- 深采筛选改为按记录语义分类：WMESH 排除 `display clock`、时区、prompt 和普通 raw，RSSI 必须包含 MAC 与真实采样，Radio/Status 分别限制为 telemetry 和生命周期记录；筛选条件写入 cursor，切换筛选取消旧请求，暂停恢复从原 cursor 补拉。
- CT/CW 深采会话按钮复用 Online MR 活动/历史分析页并提供缺失或导航失败反馈；深采表格和 Ping 图形浮窗使用 flex 可用空间与 `ResizeObserver` 响应最大化/恢复。Syslog 默认列顺序升级为 v2，保留用户自定义布局并迁移旧默认布局。

### 双版本打包与发布

- 新增 Windows 一键 Full/Customer 双版本打包入口，补齐依赖检查、阶段日志、运行时恢复、并发日志归档、`pnpm` 环境回退和 Windows 双击换行兼容。
- 修复 Full/Customer 功能模板生产能力缺失、客户版 smoke 误用 Full 门禁及临时 `pnpm` 代理被清理的问题，双版本制品现在按各自固定功能基线验收。

## v1.4.7 - 2026-08-05

### 版本与功能交付

- 删除系统设置中的完整运行时功能矩阵，改为只读“当前版本状态”和退出会话预览、清理历史覆盖、重新加载 Gate 等显式维护动作；Full/Customer 模板统一在“版本与功能交付”维护，会话预览不再持久化运行时覆盖。
- 客户版配置合并为“不交付 / 交付并显示 / 交付但隐藏”三态，业务模块、页面操作和只读技术能力分层展示；依赖问题由 Backend 结构化返回并支持只修改草稿的自动补齐。
- Feature Registry 拆分界面父级、运行依赖和交付依赖，并补充共用技术 Capability；修复客户模板的列车在线、轨交任务控制和 Online MR 操作交付闭包。
- Full/Customer 版本资源注入前增加 Profile 完整性、依赖闭包和内部/非正式功能泄漏校验，异常时构建直接失败并输出具体链路。

### 局点与数据管理

- 局点列表新增线路名称和项目类型展示与维护，支持只修改显示名称的安全重命名；历史局点缺少字段时保持可读并明确提示未填写，不改动稳定 ID、物理目录和历史任务关联。
- 局点操作收敛为审计、查看清单、切换和“更多”菜单；普通非当前局点经完整名称强确认后原子移动到数据根 `.trash/`，当前局点、Demo、空壳局点、活动任务、锁定目录和越界路径均明确拒绝。原空壳 cleanup 与 Demo 重建流程保持独立。
- 2026-08-06 Electron 客户端人工验收通过：系统设置可进入局点维护，局点信息展示/编辑和安全删除入口可见；本次记录为当前客户端人工验收结果，不替代真实安装包和现场数据全量验收。

### 工具集与设备任务交互

- 外部终端配置入口迁移到工具集，集中维护 SecureCRT、Xshell、PuTTY 的程序路径、默认终端、会话目录、端口和编码；旧系统设置链接继续兼容跳转，工具集可创建或复用终端快捷入口并实时校验路径。
- 设备任务生成 Artifact 和批量更新详情改用可持续通知展示，支持按具体任务另存、打开文件、定位目录和查看结果明细；通知在组件离开或完成操作后安全关闭，保存失败可直接重试。

### 轨旁 AP 主数据边界

- 普通 WPS 在线表格同步升级为本地轨旁 AP XLSX 的版式镜像：按本地工作簿顺序重排业务 Sheet，恢复合并、列宽、行高、字体、填充、数字格式、对齐、换行和边框，并将 `_NetConsole*` 系统 Sheet 移到末尾隐藏；`AP上线情况概览` 只格式化本次顶部追加块，非关键 WPS 格式 API 不支持时返回 `SUCCESS_WITH_WARNINGS`，不把已成功写入的核心数据误报为失败。

- 修复 AC 在线 AP 只有 AC 侧 LLDP 上联交换机身份时必须手工执行 ZTE 交换机“详情更新”才能进入轨旁业务的问题：新增同局点唯一交换机身份索引，按 UUID、Chassis/MAC、管理地址、规范化 system name、设备别名依次解析，并通过交换机正式站点与逐站规划生成只读运行态投影；多候选保持冲突，不做模糊匹配或首条回退。
- 轨旁业务页、上线概览与 XLSX 待关联明细统一返回交换机未匹配、交换机身份冲突、交换机站点资料不完整、AP 规划缺失、规划站点缺失/无效等互斥原因码和结构化证据；移除把所有未完成关联都描述为“未关联 AP 规划”的笼统提示。
- 上线概览缓存 revision 纳入 `devices/device_facts/device_interfaces` 交换机身份变化；业务页继续复用来源指纹 R1/R2 查询期原子重建，设备身份、AC LLDP、交换机 LLDP、规划或站点事实变化后自动重算，无需新增刷新按钮、持久快照表或详情更新专用触发逻辑。
- 轨旁 AP 业务工作区启用 singleton KeepAlive，保留查询、站点、仅异常筛选、分页、范围弹窗、任务和表格滚动位置；普通返回立即显示旧结果且不重复请求，数据过期或相关任务完成时静默刷新，局点切换淘汰旧请求和旧投影。
- 轨旁 AP 主表的车站交换机、AP MAC 和当前轨旁 AP 右键菜单统一显示“打开外部终端”，并保留复制单元格、复制整行；交换机使用业务行精确设备 UUID 及设备管理预检链，AP MAC 与当前轨旁 AP 使用同一组 FIT-AP `ac_id + ap_id` 并复用 AC 管理 options/launch、终端选择、提示和防重复逻辑，不按名称、MAC 或设备管理 AP 记录二次匹配，也不返回凭据。
- 2026-08-06 Electron 人工验收通过：轨旁 AP 业务切换页面后查询条件、分页和已有结果保持；右键车站交换机可打开对应交换机，右键 AP MAC 或当前轨旁 AP 可打开同一条 FIT-AP 资源目标，菜单文字、终端选择和成功/失败提示与 AC 管理一致。
- 基础资料编辑快照增加子页作用域：总览、站点与区间、轨旁 AP、轨旁 AP 规划、列车与车载 MR 各自锁定、加载基线、维护草稿、取消和保存；后端同时限制快照依赖与允许提交的实体类型，跨子页载荷在写事务前拒绝。
- 轨旁 AP 规划资格与主线区间拓扑资格拆分：启用的普通站、车辆段和停车场都生成逐站规划，车辆段/停车场保持节点类型且不生成主线区间；10 个普通站加 1 个车辆段稳定得到 11 行规划，新增特殊节点默认 AP 数为 0、VLAN 为空。
- 基础资料页改为每个子页独立的 `LOCKED / UNLOCKED_* / READ_ONLY` 交互；页面顶部不再承担全局解锁、保存或取消。脏子页切换提供“保存并切换 / 放弃并切换 / 取消切换”，目标子页保持自身锁定与草稿状态。
- 轨旁 AP 规划表移除数字输入步进控件及其占位，统一列宽来源，支持 Excel 多行粘贴、Enter 下移、Esc 恢复和滚轮防误改；规划页从设备管理生成时只接受正式 `matched_station_id`，不创建、解锁或保存站点。
- 新增物理 `devices.station_id`、`ap_extension_points.station_id/section_id` 及稳定 ID 迁移，统一事务按依赖顺序保存并在来源变化时只刷新一次 AP Identity；普通 GET 保持文件指纹只读。
- 修正轨旁 AP 页面与导出上线概览的统计边界：仅 AP 规划维护中带有效 `station_id` 的规划站点和已关联在线 AP 进入业务统计；未关联在线 AP 只作数据质量提示，不再生成伪站点行或进入上线合计。逐站和合计强制满足上线不超过规划、上线加未上线等于规划、上线率不超过 `100%`，AC/FIT-AP 全量资源数量保持不变。
- 轨旁 AP 业务改为以设备管理中的车站交换机候选端口和 AC FIT-AP/光衰运行态为主要生成来源；交换机尚未绑定基础资料 `station_id`、在线 AP 尚未匹配基础 AP 资料时仍生成业务行，基础资料只补充稳定站点和工程属性，页面诊断相应改为“基础资料待补充”。
- 修复轨旁 AP 上线概览在车站交换机尚未写入 `station_id` 时各站上线数全部为 0：运行态证据现在可将设备管理 `station` 与当前正式站点做唯一规范化匹配，再以交换机 LLDP 完整 AP MAC 精确关联 AC FIT-AP；歧义站名、多站同 MAC 和阶段不一致仍不计数，且不写回基础资料或设备绑定。
- 统一 AC/FIT-AP 与轨旁 AP 业务的双侧接收光判定：AP Rx 或交换机 Rx 任一最新有效值严格低于 `-13.90 dBm` 时即标记“光衰大/严重告警”，等于边界值仍为正常，Tx 不使用该接收光门限；后端陈旧 `normal` 不能覆盖数值越界，一侧缺失时综合状态为数据不完整而非正常。`WA6522` 统一为“不适用”，不执行双侧阈值，也不进入光衰异常数量、筛选或导出。
- 2026-08-06 Electron 真实局点人工验收通过：`WA6528X-E` 样本的 AP Rx 为 `-7.72 dBm`、交换机 Rx 为 `-19.10 dBm` 时，交换机侧与综合状态均正确显示“光衰大/严重告警”；本次验收只确认双侧光衰展示与聚合口径，不代表 AC/FIT-AP 全量现场工作流完成。
- 修复 ZTE 车站交换机执行轨旁 AP 全部、站点或单 AP 更新时只刷新光模块、接口状态仍停留在旧快照：轻量分支现在同时采集 `show interface brief` 并更新管理/物理/协议/综合状态，沿用既有 PVID、VLAN 和端口模式等稳定详情，不增加逐端口详情命令。
- 收紧轨旁 AP 实时状态准入：每次交换机更新记录本轮采集标记，接口和光模块只有通过表头、非空和完整性校验后才成为当前快照；连接失败、空输出、解析失败或不完整结果会保留历史表但不再显示为当前链路和光功率，任务明确显示部分成功及失败数据域。页面分别展示接口和模块采集时间，历史时间带“历史数据”标记。
- 端口状态与模块状态拆分：接口 `DOWN` 时链路列显示 `DOWN`、综合列显示“链路断开”，交换机模块列继续显示模块正常、功率异常、无光或无模块，避免把端口状态误当作光模块故障。
- 补齐轨旁 AP 业务查询对交换机接口和光模块快照的时间、数据状态映射，采集时间不再显示为空，并分别区分当前与历史数据域。
- 轨旁 AP 业务显式返回交换机/AP/规划/最终站点身份和一致性原因；LLDP 生产关联只接受精确 MAC，IP、系统名和名称相似度降为诊断。
- 修复缺少基础 AP MAC 时轨旁 AP 业务无法显示规划归属站点：当前车站交换机 LLDP 的完整 AP MAC 与 FIT-AP 唯一精确匹配后，只读投影交换机稳定 `station_id`；多站点或无证据仍保持待关联，并在交换机绑定或 LLDP 更新后失效上线概览缓存。
- 站点名称统一保留基础资料中的显式编号并显示为 `01-站名`；设备来源生成兼容编号站点，轨旁 AP 业务按车站交换机、接口逻辑顺序升序展示，不再依赖设备管理中的站点名称排序。
- 旧规划兼容模板升级 schema v4 并要求车站 ID；迁移脚本默认 dry-run，apply 需副本哈希和显式确认，分域报告安全、歧义和未解析关系。

### MESH Peer 身份与来源治理

- AP Identity 新增物理 AP 单值/批量入口和 Peer 批量入口；批量查询在同一只读事务内固定 index/source revision 并集合读取 alias，每个结果携带本批 revision。
- MESH distinct Peer 映射改为一次 `resolve_peer_macs()`，identity-only remap 直接发布该批 revision，不在解析完成后重新读取版本。
- 地面无人值守移除基础资料、AC Radio 和 Alias 私有字典，历史页按 distinct Peer 批量解析，实时 Syslog 使用 revision-aware 缓存；物理 AP MAC 不再被当作 Peer Radio 证据，身份 entity/revision/status/source/reason 随既有事件详情持久化。
- 新增 AP Identity 消费者审计矩阵和架构门禁；AC Mesh-Link、Vehicle/Online MR、无线扫描及基础资料直查等遗留旁路列为显式后续项，不宣称已全部接管。
- MR/MESH Peer 生产匹配移除 H3C 36 位前缀和 Peer 名称回退，只接受实际 Radio/BSSID/BBSSID 或公共 R1/R2 函数生成的完整精确 alias；无证据和多候选分别保守返回 `unresolved/ambiguous`。
- H3C Radio alias 仅由明确 H3C、合法且末位为 `0` 的物理 AP MAC 生成；末位为 `F` 的 Radio 观测和非 H3C 数据不再二次衍生。合法 `source_revision=0` 不再误报索引过期，缺索引、过期、未采集精确 alias、未命中和重复 alias 分别返回可诊断原因。
- Identity source revision 只监听 AP 身份来源和被 FIT-AP 引用 AC 的厂商字段；无关设备与 `device_facts` 更新不再使索引过期。基础资料和光衰写任务在来源提交后按批次收口索引。
- 原始 Peer、Peer Radio 与解析物理 AP 身份在数据库查询、页面、图表、主链路、报告和链路明细中分层展示；同名不同 MAC 不再合并为同一物理 AP，历史 detail 库缺少新身份列时继续只读兼容。
- 健康的 MESH detail 库重新解析时只原子重映射 AP Identity 投影，保持原始 Peer、时间、RSSI、Busy、主备链、链路状态、样本和事件不变；detail 缺失、损坏或 schema 不兼容时才回退到受保护 raw 重建。
- 修复历史 MESH identity-only remap 的持久化键契约：mapping、resolve cache 和新写入链路键统一使用 12 位紧凑 MAC；单事务完成后回读校验覆盖、状态、行数和事实指纹，零写回不得发布 `ready`。健康 parsed 来源可通过维护脚本幂等恢复，无需改 schema 或重解析 raw。
- 修复 identity remap 完成后当前 MESH 详情仍显示旧身份投影：任务终态按受影响会话自动失效详情缓存，页面停用期间完成的任务在重新激活时刷新；顶部“刷新结果”同时读取概览、当前会话和活动标签，并保留筛选、分页与当前标签。
- 来源列表、批量操作和当前详情新增受控删除：可只删解析结果并从归档 raw 重建，也可删除当前数据根内归档副本、派生结果、指纹和关联报告后重新导入；外部原文件永不删除，失败使用 quarantine 补偿恢复。
- 2026-08-07 三局点真实 MESH 原始日志、局点数据库和基础资料人工回归通过：宁波 12 号线 `1581/1581`、宁波 6 号线 `51/51` 均按设备现场证据完成匹配；绍兴 1 号线按可匹配范围验收，`eligible=290` 且 `290/290` 成功关联，另有 `164` 条基础资料缺失或无效导致的正常 `unresolved`，异常漏匹配数为 `0`。绍兴不要求所有 Peer 全量匹配；无充分证据的记录保持 `unresolved` 或 `ambiguous`，不得按名称、站点、MAC 前缀或顺序强行关联。

### MESH 图表与导出

- 修复 MESH 主链与轨旁 RSSI 双图缩放不同步、轨旁数据被压成竖线和连续拖动回弹：图表重建后会恢复实际 DataZoom，拖动期间只本地同步 viewport，主链与轨旁窗口结果并行查询并成组发布；失败、413、取消和乱序响应保留上一组图表。
- 链路明细导出和主链路明细统一使用同一份 AP 位置快照，补全归属站点、区间、里程和方向；轨旁图文案统一为“轨旁 AP 信号图”，不再把不同业务图混称为普通轨旁信号。
- 修复 RSSI 零值连续段和降采样失真：同一自然秒内重复上报的 `0` 不再误判为持续区间，跨自然秒的持续区间保留精确边界，隐藏零值后的首个有效恢复点和关键帧不再丢失。
- RSSI 主链与轨旁 AP 图优先按自然秒保留真实采样；大日志安全渲染上限由 2,000 提升至 20,000 点，超过上限时按时间抽样并保留切换、异常、断点和极值等关键帧。

### Worker 协议与 FIT-AP 刷新

- 修复轨旁 AP 业务 XLSX 导出请求把 proposal 展示字段误发给严格 DTO 导致 422；前端现在只发送 `generated_at/suggested_name`，继续复用用户预选保存位置与 Export Process。
- 设备管理连接测试完成后主动重新加载设备列表，测试结果、连接状态和更新时间无需手工刷新即可显示。
- AC 总览、轨旁 AP 业务、AP 扩展、FIT-AP 资源读取和光衰读取的 Worker 终态改为计数、摘要和有界 Identity 聚合；配置正文/Diff 与旧无线扫描结果按 JSON 编码字节预算返回有界预览，完整配置和差异继续通过受管 Artifact 获取。
- 轨旁 AP 关联诊断明确区分 AC 侧 LLDP `conflict/multiple` 与唯一车站交换机 AP MAC 证据；冲突时保持待关联并提示重新采集 LLDP 或补充基础资料 MAC，不使用名称、IP 或运行状态强行归站。
- 修复 758 台 FIT-AP 光衰全部采集并入库后，完整资源、光衰和 Identity 明细形成约 4.81 MB（4,813,638 bytes）Worker 终态帧而导致任务失败；collect 终态改为有界持久化摘要，单 AP 日志耗时改为不含线程池排队时间，Windows 64 并发上限和设备命令保持不变。
- 修复大局点“更新 AC 信息”和单 AP“深度更新”在数据已成功入库后仍因完整资源快照超过 Worker 1 MiB 单帧限制而失败；两类任务改为返回有界持久化摘要，页面按 `reload_required` 重新读取 SQLite。
- FIT-AP collect 终态改为有界持久化摘要，不再携带完整资源列表；974 AP、758 LLDP 规模由任务摘要回执，页面通过分页 GET 重新加载 SQLite。
- FIT-AP 批量刷新加入 `display wlan ap all radio verbose filter bbssid`，使用独立 120 秒读取超时；该命令失败或空结果会保留 raw 并返回明确 BBSSID 状态，但不丢弃必需命令已采集的 AP 资源。
- FIT-AP 详细采集新增全量/选中两种受控范围，使用 `display wlan ap name <name> verbose` 写入 AP 与 Radio 详细表；目标由当前 AC 资源校验，任务终态只返回有界摘要，raw/命令记录仍保留。
- 修复 FIT-AP 直连 LLDP 两种动态表头的字段定位，支持 `System Name` 位于表首或表尾；邻居 MAC 优先匹配，泛化邻居名 `H3C/Comware/Switch` 不再单独绑定设备，多候选保留 `ambiguous`。
- 自动关联站点与手工元数据覆盖分离：基础资料 AP MAC、LLDP 交换机站点和 AC 原始站点仅作为只读证据，只有显式保存 `station_id` 才写入正式元数据。新增受控 LLDP 派生投影修复，默认 dry-run，显式 apply 才清理当前投影，历史与 raw 保持不变。
- 受控现场样本验证通过：H3C AC 资源刷新 974 台 FIT-AP、758 条 LLDP/Radio 证据；WA6522 与 WA6624X 直连 LLDP 两种表头各完成单台 raw 采集与解析。现场验证仍不等同于 Electron 全量人工验收。
- Worker 写帧前执行 1 MiB 字节检查，超大结果改发小型结构化错误；协议失败等待子进程退出后发布唯一终态，并在任务详情展示 reason、stream、frame/max bytes、exit code 和数据是否已落库，不影响 Backend 健康接口。

### 轨旁 AP 查询性能

- 轨旁 AP 逐站规划改为只读取 `ac_trackside_ap_plan(mode='unified')`；清空后维护页、上线概览、PVID 核验和共享范围均保持空规划，不再把历史 VLAN 分组或旧模式行投影成已删除规划。数据库初始化也停止从逐站规划生成历史 VLAN 分组，既有历史表和设备关联数据保持不变。
- 基础资料 AP 列表改为 SQLite 先筛选、排序、计数和分页，再只为当前页批量拼接 AC/MESH 运行态与质量问题；空占位行不再计入分页总数，普通 GET 不重建 Identity 或写业务 revision。
- AP 上线概览改为轻量聚合和 revision-aware 缓存，完整排除项与待关联在线 AP 改为按需分页接口；查询阶段耗时超过 2 秒记录 warning。
- 前端查询超时不再自动重试，同路径并发 GET 复用在途请求；自动重试仅保留 502/503/504 和明确的短暂网络错误，避免慢查询重复压入 Backend。

## v1.4.6 - 2026-07-30

### 全局查询部分刷新稳定性

- Online MR、无线综合看板、AC/FIT-AP、Agent 任务详情和局点存储查询改为按数据域独立结算；单个子接口失败时保留最后成功数据，成功接口仍立即更新。
- 失败提示统一为“部分数据刷新失败，已保留最后成功数据”，恢复时只清除对应域错误；基础资料和无线看板未加载指标显示 `—`，不再把未知状态当成真实 `0`。
- 新增覆盖单域失败、部分成功、单域恢复和保留旧数据的前端行为测试。实现提交：`a13eb8ac`。

### 基础资料部分刷新

- 基础资料总览、站点、区间、数据质量、轨旁 AP、列车、车载 MR、关联关系和导入治理改为按接口独立落值、独立恢复；单个接口失败时保留最后成功数据，并显示可展开的结构化错误，不再把 `/api/health` 在线误报为 Backend 整体离线。
- 轨旁 AP 规划与上线状态独立加载和提示；上线状态失败不影响规划表显示、编辑或真实校验计数。轨旁 AP 业务按来源区分未加载、部分可用、加载失败和真实零值，FIT-AP 或单台设备事实失败时保留已成功构建的候选端口行。

### 轨旁 AP 逐站规划

- 基础资料中的轨旁 AP 规划进一步收敛为序号、车站名称、AP 数量、AP 管理 VLAN 和备注五字段；移除规划方式、VLAN 组、边界、拆分合并、IP、掩码、网关和全局阻断问题。同 VLAN 跨站合法，站点必须匹配当前基础资料。
- 新增 AP 上线情况概览；规划 AP 总数量由用户维护并作为上线率分母，实际上线按稳定 `station_id` 汇总现有 FIT-AP 在线状态，未上线取两者差值，总上线率按合计数量计算。轨旁 AP 参考资料记录数不再作为分母；规划为 `0` 或实际上线超规划时上线率显示 `—`，并保留真实数量和异常状态。
- “下载模板”生成 5 列 `AP规划`、`字段说明` 和隐藏 schema v3 元数据的 `轨旁AP逐站规划模板.xlsx`；“导出当前”读取已保存规划，并增加只读 `AP上线情况概览` 工作表，百分比为数值格式、合计行按 719/945 等总量计算。导入只读取 `AP规划`，在前 10 行搜索表头并保留错误行，少量错误不阻止有效行应用；旧工作表名、旧 8/22 列模板继续兼容，历史 IP/掩码/网关/组字段读取后忽略。导出复用共享用户目标协调器，取消不创建任务，保存失败保留 Artifact。
- 轨旁 AP 业务页面、业务明细导出和上线概览统一按当前项目、显式建设阶段、`work_scope_status=included`、有效 `station_id` 与稳定 AP 身份过滤；暂不参与、跨项目和未匹配在线资源进入排除项，同一 AP 跨 AC 去重，带序号/不带序号站名不再形成重复统计行。
- `ac_trackside_ap_plan` 扩展为逐站事实表并随基础资料单事务保存；旧 VLAN 分组表、兼容 API 和专用保存 Job 保留但不再由活动页面调用，无逐站记录时可只读投影旧数据。
- PVID 最终核验在 AP 身份解析后按 AP 自身 `station_id` 读取该站 `management_vlan`；不通过 VLAN 反推站点，多个站共用同一 VLAN 不产生冲突。

### 轨道交通地面无人值守

- 修复 2026-07-29 真实长 Ping 查询的 DTO 500：内部 raw point 字段不再直接进入公开响应，Backend
  生成 `run_id + target_ip` 稳定查询身份；目标 IP 唯一时不再被历史 MR UUID 漂移排除，冲突和身份
  不一致返回结构化错误。首次成功后才增量，历史运行保持静态；失败展示 request ID、Backend 健康和
  Registry/扫描/匹配诊断。
- Syslog 新增选中、当前筛选和当前运行三种安全删除。删除先预览再输入运行日期/局点名确认，仅对已完成
  run 的 CLOSED/RECOVERED/PENDING active NDJSON 创建一个 Job；活动/OPEN/READY/路径/锁/revision
  异常全部阻断。文件使用 `.part + fsync + os.replace`，Registry/派生事件按 provenance 单事务更新并
  写前后 revision 审计，READY ZIP 不可变。
- 时间轴和 Syslog 改用公共 `NcLogWorkspace` 与 `NcDataTable.fillRemainingHeight`，表格填满剩余区域且
  只有 table body 纵向滚动；时间轴增加精确服务端分页和搜索，Syslog 筛选分常用/高级两级。
- 固定 MR 临时 Syslog Profile 升级为 v2，在 `default deny + WMESH` 基础上增加 IFNET 和 CFGMAN
  notification；Profile 新增默认开启的自动补齐开关，关闭后启动、新上电和手工配置检查均保持只读。
  写入仍只补齐白名单缺项、`return` 后执行两条只读复查，不执行 `save/undo/quit`，同 IP 端口冲突继续阻断。
- UDP Runtime 新增 CFGMAN 通用 `-Key=Value` 解析和 IFNET WLAN-Radio 状态投影；同一 MR 的 SNMP
  CFGMAN 与 IFNET 按 ±3 秒高置信、±10 秒中置信关联，识别射频关闭、开启、毫秒级短暂中断和频繁切换。
  原始三条报文全部保留，结构化事件去重，当前状态从可重建投影表读取。
- CFGMAN 明确只作为配置操作来源，不触发 SSH、`display info-center`、配置漂移检查或 Profile 修复。
  页面新增 CT/CW 射频与控制来源、运行概览指标、Syslog 事件族/来源/状态/关联筛选和综合事件详情。
- 当前服务状态不再回退最近一次运行：无活动运行时按 Profile 返回“未启用/等待运行时段”，活动运行、
  最近运行、活动操作和最近终态操作分别查询；运行选择器统一驱动 Ping、Syslog、时间轴和深度采集。
- 页面移除 5 秒全量刷新，改为按状态、操作、健康和活动页签独立轮询，增加防重入、请求取消、代次丢弃、
  隐藏暂停、恢复增量刷新和错误退避。正线车辆、Ping、深度采集、时间轴、Syslog 和归档表改为少量行
  按内容结束、超限表体内部滚动，空态和分页不再被固定 `clamp` 高度推到页面底部。
- 运行概览新增“UDP Syslog 与 MR 日志回传”状态区，集中显示保存目标、本机/外部地址有效性、推荐网卡、
  Receiver、本地监听端口、目标端口、最近接收、身份冲突、队列和丢弃；Windows 端口检测使用 IP Helper
  只读 endpoint 表，不绑定现场端口，也不会把 NetConsole 自身监听误判为其他进程占用。
- Ping 曲线迁入可拖动、八向缩放、最大化和位置恢复的 Vue 非模态浮窗；没有遮罩，浮窗打开时主页面仍可
  切页、筛选和滚动，同一窗口可直接切换目标，关闭或离开路由时释放 ECharts、Observer 和事件监听。
- 活动 Ping 首次加载最多 3000 点，之后约 1.8 秒按 OPEN 文件字节偏移最多补拉 200 点；前端稳定去重、
  乱序重排并维护 3000/10000 点环形缓存，不重建图表或重置用户缩放。修复页面“列车07”与 Registry
  `_07` 身份不一致导致存在真实逐包文件却误报 `SUMMARY_ONLY` 的问题。
- 历史 Ping/Syslog 可从 READY ZIP 流式读取，支持 ACTIVE/ARCHIVE/MIXED、稳定去重、运行实际时间范围、
  文件预筛、查询预算、扫描诊断和保留丢包点降采样；旧 Syslog 在内存中只读重解析，不修改 NDJSON。
- 归档新增七页签详情、文件清单和只读重新校验；ZIP 与汇总 JSON 使用独立严格 Artifact 端点。后端校验
  READY 状态、受管路径、大小、SHA-256、manifest、成员哈希、CRC 和压缩预算，Electron 只放行两个精确
  endpoint，不接受 Renderer 物理路径。
- WMESH 链路建立、断开和主链路切换按 Peer AP MAC、显式 Radio/BSSID、H3C Radio 派生规则和唯一
  Alias 只读补全轨旁 AP 展示；AC Detail 使用 30 秒缓存，页面区分工程名称、AC 配置名称与事件状态。
  多候选保持 `AMBIGUOUS`，主链路进入或离开空态分别显示“无主链路 → 新 AP”和
  “旧 AP → 无主链路”，不写 AP Identity 主数据。
- 新增 50k READY ZIP Ping、500k active Ping、100k Syslog、36 MR/30 天 Registry、30 分钟页面轮询、
  10 分钟 Syslog 自动刷新和 100 次图表开关规模门；长期边界已并入
  [地面无人值守](./rail-transit/ground-unattended/README.md)。

### MR/MESH 分析性能

- 新增可重建的 MESH 中央目录索引，将 Profile、来源和会话摘要集中查询；列表和详情请求不再逐个打开来源明细库，原始日志、来源记录和解析结果继续分离保存。
- 导入预览改为轻量上下文和分页查询，同批次同名日志继续按独立成员 ID 隔离，正文指纹去重、归档命名和历史兼容规则保持不变。
- 新增 36 Profile、1000 来源的隔离性能基准；请求链数据库打开次数由 3037 次降至 2 次，明细库打开次数由 3000 次降至 0 次，测试数据根在基准结束后自动清理。

### 配置对比

- 配置采集中心与 AC/FIT-AP 配置快照统一使用跨模块只读配置 Diff Viewer，共享 Monaco Worker、Model 生命周期、并排/内联、换行、导航、主题、大文件保护和结构化降级；两个业务模块继续独立获取数据和管理 Store/任务。
- AC 同批次 running/saved 对比响应新增左右完整清洗正文、标签、结构化差异行和计数摘要，仍只按快照 ID 与受控局点相对路径读取，不返回绝对路径；缺失、失败或 0B 快照明确禁止对比，Renderer 不再从 Unified Diff 推测完整配置。

### 窗口与标签会话

- Electron 冷启动继续忽略历史窗口位置、尺寸和状态，在当前主显示器工作区最大化显示；同时不再恢复主窗口或附加工作区的历史标签、顺序、活动路由和窗口快照，固定从单个 Dashboard 开始。
- 工作区标签和 Main-owned 快照改为当前进程内存状态。关闭主窗口到托盘、托盘恢复和第二实例唤醒继续复用现有 BrowserWindow，不重新加载、不清空标签且不重复最大化；完全退出、异常终止和 `app.relaunch()` 后的新进程重新初始化。
- 冷启动精准清理旧 `workspace-layout.json`、`netconsole.workspace.v1` 和 `netconsole.web.open-page-tabs`，不清理主题、局点、表格列配置、设备设置或任务历史。

### 导入导出文件选择

- 全部可见 Vue 路由完成导入、导出、模板、报告、Artifact 和受管下载审计。设备、AC、轨道交通、配置、网络工具、命令说明与日志的任务型导出统一为“先选择最终路径、再创建任务”，取消不提交，任务完成后不再突然弹出第二个保存窗口。
- 新增固定导出动作注册表和共享用户目标协调器，使用 Renderer 当前会话绑定任务与 Main 授权路径；Artifact 落盘继续校验大小和 SHA-256，保存失败保留 Artifact，可在任务中心重新选择位置且不重新生成。历史 Artifact 保持用户点击后另存。
- 导入入口统一保证用户触发、取消不预检、处理后清空 file input；OmniPeek 和局点包保留既有专用选择流程，远程 SFTP 批量下载保留受管文件区语义。Browser 开发模式只报告下载已启动，正式 Electron Bridge 缺失不回退浏览器下载。
- 新增静态入口审计与共享协调器行为测试，禁止生产 Vue/TS 新增未登记任务导出、Renderer 下载旁路、测试输出目录或用户 Downloads 默认路径。永久规则见 [用户文件交互契约](./export/USER_FILE_INTERACTION.md)。

### 设备当前工作状态

- 修正设备“投运状态”的业务语义：建设阶段继续独立保存，工作范围收敛为 `included / excluded`，页面显示“参与当前调试/暂不参与”，不再把一期既有运营设备描述为暂停运行、未并网或退役。
- 设备管理和配置采集默认只显示 `included`，无人值守、AC 与轨旁 AP 等自动候选和执行前复核使用同一规则；`excluded` 仍可筛选查看，并允许用户明确发起连接测试、详情刷新、配置采集等手动只读操作。
- 数据库以加法迁移新增 `work_scope_*` 字段并保留旧 `operation_status*` 列；旧 `in_service` 映射为 `included`，其余四个已知旧值映射为 `excluded`，未知值阻止迁移并保持原库不变。CSV 新模板使用“当前工作状态”，旧“投运状态”模板继续兼容导入。

### 工具集

- Electron Desktop 新增一级“工具集”模块，支持用户自备 Windows EXE 的分类、搜索、收藏、常用排序、状态刷新、重新定位、图标、编辑、删除记录、启动和资源管理器定位；Browser 隐藏导航并拒绝直接访问。
- 工具注册表独立保存到 Electron userData，升级为 schema v2，支持 v1 无损升级、来源类型、启动权限与普通/管理员启动统计；继续使用 Windows 路径大小写去重、串行原子写与损坏文件诊断恢复，不进入局点数据库、数据根或迁移/结果包。
- 重新划分工具配置边界：iperf3/fping 留在系统设置“网络测试组件”，SecureCRT/Xshell/PuTTY 的外部终端配置迁入工具集并可添加实时引用卡片；IPOP 从系统设置 UI 移除，旧 `ipop_path` 经幂等、失败可重试的一次性迁移进入工具集，后端旧字段与动作暂留兼容。
- Renderer 启动严格只传 `{toolId, launchMode}`；Electron Main 从 Store 或当前系统设置解析可信路径并复验。普通启动使用参数数组和 `shell:false`，管理员启动通过固定 JSON stdin 的最小 Go helper 调用 `ShellExecuteExW(runas)`，禁止 PowerShell/CMD、通用命令和提升 NetConsole 自身；UAC 取消返回 `ELEVATION_CANCELLED` 且所有失败路径不增加统计。真实 UAC、普通用户和正式安装包 helper 状态为 `IMPLEMENTED_UNVERIFIED`。

### 版本与发布

- 正式产品版本升级到 `v1.4.7`，同步 Python 版本事实源、Electron 包版本、Web/Electron 产品标题、内置更新日志和发布文档；正式安装包继续使用 Git 提交号、UTC 构建时间和 dirty 状态记录唯一构建身份，自动构建只记录 `real_windows_install_status=PENDING`，不能替代后续 Windows GUI 安装验收。

## v1.4.5 - 2026-07-29

### 设备详情与表格偏好

- 设备详情抽屉、完整页、页签与表格宿主统一为连续可收缩的纵向布局；筛选和来源信息保持自然高度，接口、光模块、LLDP、配置、任务记录及关联业务表格占用剩余空间并在表体内滚动，分页器固定跟随表格，避免内容区被挤压或出现双重滚动。
- 设备主列表和详情分区使用稳定的 Electron 表格偏好键，持久化列显隐、顺序、固定方向和手工列宽；浏览器开发模式保留 localStorage 回退。列定义变化会与现有偏好安全合并，损坏或不兼容版本回退默认，恢复默认布局会清除当前表配置。
- 接口、光模块和 LLDP 默认顺序统一复用接口名自然排序，由后端在完整筛选结果上排序后再分页；接口与光模块按接口数值层级升序，LLDP 再按邻居系统名、邻居接口和稳定记录 ID 排序。严重性筛选、刷新和翻页保持全局连续顺序，用户主动选择其他受支持列时使用服务端排序，取消后恢复接口自然升序。

### 轨旁 AP 业务

- 轨旁 AP 业务曾新增交换机侧和 AP 侧共用的 `-13 dBm` 接收光功率维护线；该历史口径已在 v1.4.7 收口为仅 AP Rx 使用固定 `-13.90 dBm` 业务门限，交换机侧恢复按模块自身门限判断。
- VLAN 展示去除与独立 PVID 列重复的 `Native/PVID <VLAN>` 片段；正式表格和业务导出移除“双向光衰”展示列，内部采集与存储字段保持兼容。
- 正式页面移除厂商 Adapter/Profile/接口采样开发区和页面级“打开任务中心”按钮；更新与导出不再自动打开任务窗口，进度继续通过顶部全局任务入口查看。页面改为剩余高度自适应表格布局。

### 全局任务中心

- 修复程序化 Element Plus Notification/Message 缺少按需样式时终态通知作为普通块级内容出现在页面底部的问题；通知显式挂载到 `document.body`，保留终态去重，并增加可键盘操作的“查看详情”按钮。
- 完整任务详情抽取为全局复用的 `TaskDetailDrawer`。通知、任务列表、操作菜单、运行中悬浮卡片及携带 taskId 的 Electron 事件均在当前页面直接打开详情，不再切换路由；只有“进入完整任务中心”进入 `/tasks`。详情选择增加请求代次校验，关闭时清理日志和临时下载状态。
- 任务中心新增成功、取消、过期、已处理告警和全部历史的受控软清理，以及单条“标记为已处理 / 从列表移除”；`tasks.db` schema v3 持久化过期、确认和软清理审计字段，重启后已清理记录不会重新出现。清理事务固定保护活动任务和未确认失败/告警，不删除日志、采集文件、导出结果或 Artifact。
- 顶部任务角标和托盘聚合只统计活动任务及未确认失败/告警；清理和确认通过现有任务 WebSocket 增量同步到所有已打开页面，任务抽屉统计项可直接筛选。
- 清理任务确认统一使用居中的公共模态框，动态突出待清理数量并明确数据文件不受影响；异步清理期间锁定重复操作，失败时保留确认框，成功后仅刷新全局任务状态并显示简短提示，不关闭任务中心抽屉。

### MESH 原始日志导入

- 单个 LOG/TXT/GZ 文件及 GZIP 解压正文上限由 20 MiB 调整为 25 MiB，保留批次 100 MiB、压缩比和 ZIP 路径安全限制；GZIP 损坏与解压后超限改为独立错误，并避免在用户提示中暴露内部上传成员路径。
- 通用 `meshlog.log`、`meshlog.txt` 及 GZ 复合扩展名按日志正文首个有效时间戳和同一 MR 当日序号归档；无有效时间戳使用 `unknown_date` 并保留告警，历史已归档文件不静默改名。
- 来源记录增加原始/存储文件名、raw/content SHA-256、首尾时间、日志日期、序号和重命名状态；同一 MR 正文重复导入不再复制、占用序号或启动新的解析/分析会话，跨 MR 相同正文默认阻断。
- 修复一次选择多份同名 `meshlog.log` 时预览被拒绝的问题：上传缓存为每份文件分配独立成员 ID 和内部传输路径，原始名称及相对路径继续保留，前端映射、人工确认和提交均按成员 ID 隔离；预览错误会直接显示在导入弹窗内并支持保留文件重试。

### AC / FIT-AP

- AC 管理新增独立 FIT-AP 资源 XLSX 导出，支持当前筛选、已选择和当前 AC 全部三种范围；页面筛选与导出复用同一 Query Service，导出不受当前分页限制，也不连接 AC、AP 或交换机。
- 工作簿固定包含“AP资源清单”“Radio明细”“导出说明”：AP 主表按规范化 MAC 去重并保持一 AP 一行，Radio 单独逐行展开；光衰、LLDP、站点、区间、MAC 或 Radio 缺失时保留其他 AP 并在数据完整性列标识。
- 修复 FIT-AP 资源 XLSX 字段契约：移除无实际数据的“项目名称”“线路名称”，增加来自已持久化资源/未认证资源的“AP序列号”，并将该导出 metadata schema 升级为 v2；缺失序列号仅计入数据完整性告警，不阻断导出。
- 修复 FIT-AP 资源导出排序和列宽：AP 按连接交换机、连接端口自然升序且缺失项后置，Radio 序号在最终排序后连续重排；Radio 更新时间/MAC、AP 序列号、连接端口和 AC 软件版本不再被泛化 Radio 窄列规则截断，长文本列启用换行。
- 导出复用 Export Process、任务中心和 `WebArtifactStore`。Electron 另存为校验大小与 SHA-256，浏览器走 Artifact 下载；取消或保存失败后 Artifact 保留，可再次保存。
- FIT-AP 资源页面移除旧版“AC任务”常驻状态条及页面内“打开任务中心”入口；AC、FIT-AP、光衰和 AP 操作任务继续统一进入顶部全局任务中心，不再创建页面级任务窗口或保留空白占位。

### ZTE 光模块

- ZTE 设备详情在 `show opticalinfo brief` 后仅对在线模块追加受控 `show opticalinfo <safe-interface>`，按接口合并 detail 有效值并保留原始输出；离线接口跳过，单接口失败保留 brief 并标记部分成功。
- ZTE 光模块使用设备返回的 RX/TX 低高告警阈值和原始状态独立判定，区分模块离线、RX `N/A`、低/高越界与阈值未知；等于低阈值不告警，不再进入通用 `-35 dBm` 兜底。H3C 命令、Parser 和既有状态规则保持不变。
- 光模块快照与详情增加 ZTE 设备厂商、阈值来源、设备原始状态、模式及 Vendor PN/Rev/SN；数据库使用可重复的可空列迁移，旧记录和 H3C 公开响应保持兼容。当前验证基于用户提供的 C89E 脱敏输出和自动测试，未执行新的现场连接。

### 轨旁 AP 管理 VLAN 分组

- 轨旁 AP 规划从“每站保存一套管理 VLAN”统一重构为 AP 管理 VLAN 分组模型；全线统一、每站独立和连续 1～4 站分组只决定站点/AP 的管理 VLAN 归属，全线统一模式不受 4 站上限限制。
- 修正把 VLAN 规划误做成 IP 地址规划的问题：IP、网络地址、掩码、网关、AP 起止地址、容量和重复地址均降为参考，不再生成、重算、校验或修改 AP IP，也不再阻止 VLAN 规划或基础资料保存。不同组复用同一 VLAN 仅提示，不自动合并。
- 规划页主表收敛为 VLAN 组、起止站、站点/AP 数、管理 VLAN、校验和备注；“查看 AP/参考信息”只读展示组级网络参数和既有 AP IP，站点和 AP 有效组来源转换为中文。模式影响预览只报告组数、站点、AP、管理 VLAN 和冲突/提示，不再提供地址重算。
- `devices.db` 继续兼容线路规划、VLAN 组、稳定站点成员、区间/AP 归属和 IP 参考列；旧站点级规划幂等迁移为每站一组，旧 allocation 表移除参考 IP 唯一约束并原样保留数据，规划与基础资料保存继续使用同一事务和 revision 冲突控制。
- 点表管理 VLAN 和 PVID 核验只读取已识别 AP 的有效 VLAN 组；点表 IP 优先读取既有 AP 资料，IP 缺失、非法或重复不阻断，也不再通过 IP/VLAN 反推站点。

### 无线控制器设备详情

- 修复 H3C `wireless_controller` 被通用设备详情 Profile 角色白名单错误拒绝的问题；无线控制器保持原角色和 `device_uuid`，通过独立 selector 的 Comware 通用只读 Profile 提交 `device.inventory.collect`。
- 概览、接口、光模块和 LLDP 继续复用现有逐命令采集与独立持久化语义，单项失败保留其他成功结果并记录 `partial_success`。FIT-AP、Radio、未认证 AP 和受控 AC 动作仍由 AC 管理负责；配置页继续读取 Config Collection 快照。

### 设备管理主地址与批量更新

- 设备主地址统一使用标准库规范化，并在每个局点独立 `devices.db` 内增加部分唯一索引；设备 `id/device_uuid` 保持稳定，不同局点仍允许相同地址。旧库升级先备份、再事务回填和检查，非法或重复历史地址会列出局点、地址、设备 ID/名称并保持原库不变。
- 设备 CSV 模板由 28 列扩展为 30 列，增加“设备ID”和“原主用地址”，继续兼容 28/21 列旧模板。批量更新支持按设备 ID、当前局点主地址或显式设备名称匹配，并区分仅更新与更新或新增。
- 导入预检新增逐行 `CREATE/UPDATE/UNCHANGED/NOT_FOUND/CONFLICT/INVALID` 结果和完整汇总；硬错误禁用确认，确认阶段重新预检并单事务提交。空单元格保留原字段和凭据，`__CLEAR__` 才明确清除；两台设备互换地址不会关闭唯一索引或产生半更新。
- 新建、编辑、API、CSV 与复制统一执行主地址规则；冲突返回结构化错误码和当前局点冲突设备信息。复制设备会清空副本主地址并进入编辑，不再直接产生同地址副本。

### 设备管理右键菜单

- 表格右键菜单改为传送到页面根层渲染，不再被表格滚动容器的 `overflow` 裁剪；菜单定位在渲染完成后按实际尺寸计算。
- 横向和纵向均执行视口碰撞检测，靠近右侧或底部时自动向内翻转，并始终保留 8px 安全边距；窗口缩放、滚动、失焦和 `Escape` 会关闭菜单，避免残留在错误位置。

### 设备建设阶段与原投运状态

- v1.4.5 曾以投运生命周期描述设备范围；该语义已在 v1.4.6 修正为“当前工作状态”，旧字段仅作为数据库和 CSV 导入兼容层保留。

### 版本与发布

- 正式产品版本升级到 `v1.4.5`，同步 Python 版本事实源、Electron 包版本、Web/Electron 产品标题、内置更新日志和发布文档；正式安装包继续使用 Git 提交号、UTC 构建时间和 dirty 状态记录唯一构建身份。

## v1.4.4 - 2026-07-28

### 全局任务中心

- 删除设备管理常驻任务状态条和 Electron 独立任务 BrowserWindow，任务状态入口收敛到根布局顶栏图标、右侧任务中心抽屉与右下角合并进度浮层；完整历史、日志和 Artifact 继续使用主工作区 `/tasks`。
- 全局 Task Store 复用 REST 快照与唯一 `/ws/tasks` 连接，WebSocket 高频事件以 300ms 合并刷新；前台终态只显示 Vue 通知，后台终态使用去重的 Windows 原生通知，点击后恢复主窗口、打开抽屉并定位任务。
- Electron Native Bridge 新增严格任务通知与托盘聚合计数 DTO，托盘显示运行、失败与部分成功数量；Main 不读取任务数据库，也不持有第二套任务列表。历史 `openTaskWindow` 调用保留为打开主窗口任务抽屉的兼容入口。
- Job Center 列表和详情统一识别业务结果中的部分成功、失败数与告警数，避免底层任务状态为 `COMPLETED` 时漏掉橙色告警。

### ZTE VLAN/PVID

- ZTE 设备详情 Profile v3 增加精确只读命令 `show running-config switchvlan` 与 `show vlan`，实现端口模式、PVID、Native/Tagged/Untagged VLAN、来源校验、冲突告警和失败继承；两台车站 C89E-4 七命令实机验证均为 success，中心设备不纳入轨旁 AP 业务结论。

### 开发版本识别

- 正式产品版本升级到 `v1.4.4`；源码开发态在页面顶栏追加当前 Git 短提交号，例如 `v1.4.4-<99bba059>`，工作区有修改时再追加 `-dirty`。正式安装包继续以构建元数据和安装包文件名记录完整提交身份，不把示例提交号写入正式版本源。

## v1.4.3 - 2026-07-25

### 设备文件 SSH 隧道

- 修复 Electron/Web 设备文件只为隧道生成主用地址目标的问题：统一连接策略现在按主用/备用地址与两个可替代跳板入口生成最多六条候选，空地址跳过、相同主备去重；仅配置备用地址的设备可保存、测试、出现在设备文件列表，并能继续尝试隧道。
- 连接测试、设备操作和只读 SFTP 统一使用 NetConsole 管理的严格主机密钥策略。跳板机与目标设备分别确认和阻止密钥变化，“仅本次信任”精确绑定主机、端口、算法和密钥，并可在同一流程累积两端授权。
- 设备文件页面显示原始目标角色、地址、跳板入口和逐路径失败摘要，不暴露本地随机端口；下载期间保持完整隧道资源存活，失败清理 `.part` 并返回稳定错误码。真实 Paramiko 本地拓扑已完成跳板认证、`direct-tcpip`、SFTP 目录读取、大文件哈希及资源释放验证；真实 MR 现场网络仍不可达，状态保持 `REAL_DEVICE_PENDING`。
- 设备文件 SFTP 将每条候选路径的 TCP、SSH banner 和认证等待上限从 20 秒缩短为 5 秒，失败后继续自动换路；连接状态同步显示单路径等待上限，其他设备连接场景的默认超时保持不变。

### ZTE 交换机与设备导入导出

- 修复 ZTE `show interface brief` 字段契约：`Attribute` 仅保存为介质属性，管理/物理/协议/综合状态分别持久化并进入当前表、历史表、DTO、筛选和 Vue；新增幂等 SQLite 迁移，空或未识别快照保留上一份有效数据。
- ZTE `device.inventory.collect` v2 固定接入 `show lldp neighbor brief` 与 `show lldp entry`，支持 Brief 续行、Entry 跨行描述、管理 IPv4、PVID、TTL 和 MAC Chassis；截图中 11 台 C89E-4 已按一台、两台、其余设备完成五命令只读验证，未经确认的 LLDP 候选退出 Guard。
- 设备厂商增加统一 `DeviceVendor` 归一化入口，`H3C/h3c/新华三` 统一存为 `H3C`，`ZTE/zte/中兴/中兴通讯` 统一存为 `ZTE`；本期只声明 ZTE 交换机基础支持，ZTE AC 明确拒绝。
- 设备 CSV 预览改为先严格识别 UTF-8 BOM、UTF-8、GB18030/GBK，再逐行校验并返回总/有效/无效行数、厂商/类型统计、重复冲突和结构化中文错误。正式 28 列模板保持，兼容既有 21 列现场文件。
- ZTE ZXR10 5960X-ES V2 建立第一阶段轨旁交换机 Adapter、厂商无关 DTO、只读 Command Profile 和文档样例 Parser；`show version`、接口和 DOM 均标记 `DOCUMENT_SAMPLE_ONLY`，LLDP 候选保持 `SAMPLE_REQUIRED` 且不进入普通轨旁默认采集链。
- 新增 `switch_vendor_sample_collect` Job 和受控 ZIP Artifact，固定保留 manifest、逐命令状态、版本/接口/DOM/LLDP raw 与会话元数据，并通过任务取消、分页、输出上限和凭据脱敏边界。
- 轨旁 AP 页面增加交换机选择、试验性能力状态、Profile、待实机验证项、采样启动和 Artifact 下载。ZTE 双向光衰固定为 `NOT_VERIFIED / REAL_DEVICE_SAMPLE_REQUIRED`，不使用文档样例或模拟数据生成现场 AP 关系；H3C 既有计算逻辑保持。
- 设备数据和设备模板导出统一迁入公共 Export Worker / Task Center / `WebArtifactStore` 链路，模板不再走进程内存监控的旧分支；任务按真实阶段更新进度并记录实际行数，Worker 运行时丢失或 Artifact 最终化失败会收敛为失败，不再遗留长期 `RUNNING`、0% 且无 Artifact 的任务。模板与数据共用正式 28 列字段契约，模板只输出元数据和表头。
- 设备管理页面本次主动发起的数据或模板导出在 Artifact 就绪后自动调用 Electron“另存为”；Artifact、弹窗中、取消、失败和本地保存成功不再混用同一个 handled 状态。取消、IPC 失败或任务详情短暂不同步后仍保留“保存到本地”，只有 Main 完成大小/SHA-256、原子替换和最终文件 `stat` 复验后才显示“已保存到本地”并提供打开/定位能力。
- Electron Renderer URL 增加受控宿主标记；预期 Electron 但 preload bridge 缺失时明确停止并提示完全重启，不再静默回退隐藏的浏览器下载。Save As 使用真实发起窗口作为父窗口并在弹窗前恢复、显示和聚焦；诊断日志不记录完整路径、URL、Token 或凭据。

### 工作区、局点与 MESH

- 局点数据包导入在任务真正 `COMPLETED` 后立即重新读取局点清单与数据根、刷新当前设置页数量并通知 Electron 更新托盘；提交、任务失败和刷新失败不再混为“导入完成”。
- 托盘当前局点改为使用 Backend Registry 的 `display_name`，不再将 `legacy-*` 等稳定内部 `site_id` 当作用户名称；新增“快速切换局点”子菜单，重名时才追加内部标识区分，切换请求仍回到系统设置复用既有确认、预检、快照、重启校验和失败恢复流程。
- 修复 MR 原始 MESH 日志会话导航：后端 `session_id` 作为受控 opaque identifier 处理，支持既有复合标识（包括 `:`、`.`、`@` 和 `/`），前端统一编码 API 路径；从会话列表点击“查看”可一次进入正确详情，快速切换不同会话时以最后一次选择为准。
- 顶部“当前局点”入口统一通过工作区打开或复用“系统设置 → 局点与数据管理”；设置页从标签恢复后会刷新局点列表并定位目标区域，未保存设置时不会静默切换局点。
- 局点切换新增只读预检与失败恢复：先确认目标局点及活动任务，再清理旧局点业务标签、路由 query、页面缓存和 MESH 图表资源；Electron 在所有工作区窗口完成快照收敛、后端重启并校验目标局点后才提交，失败时恢复原工作区快照。
- 工作区标签与 KeepAlive 缓存分离：普通页面默认离开即卸载，仅明确允许的 MESH 与 Online MR 页面缓存；复制标签严格遵守路由的 `allowDuplicate` 策略，避免生成不受支持的重复页面。

### 轨道交通地面无人值守

- 无人值守资格拆分为 `mainline_eligible/ping_eligible/deep_collection_eligible`：车辆段、停车场和存车线
  始终排除正线统计与深度采集，但可由默认关闭的 `ping_depot_trains_enabled` 在下一调度周期增量加入
  CT/CW 长 Ping；运行中关闭会平滑移除目标并保留历史数据。`enabled=false` 取消全部任务，
  `monitor_only/deep_collection_enabled=false` 不再误停 Ping，priority 只影响深采。场段 Ping 复用既有
  fping 分片与 10 秒预热，不启动 iPerf、Online MR SSH 或 Syslog 配置下发；无人值守索引 schema 8
  对历史列车运行按既有资格状态兼容回填位置和正线资格。
- 轨旁 AP 新增统一位置类型与正线参与字段。新增、导入和无特殊证据的历史正式 AP 默认
  `MAINLINE`，明确车辆段、停车场、存车线、出入段线、试车线和非正线保持特殊分类；迁移为加法、
  幂等并在写入前备份数据库。无人值守位置身份只接受规范化 AP MAC、Radio/BSSID Registry MAC 或稳定
  AP ID，AP 名称、alias 和站点文本不再把完全未匹配 AP 误判为正线。
- AC Mesh-Link 轮询改为每台控制器一个 `ac_mesh_link_resident_poll` 常驻 Worker Task 和一个复用的
  SSH 会话；首次连接立即采集，间隔热更新不重连，连接异常在同一 Task 内有界退避重连，任务中心不再
  每约 10 秒新增一次性刷新记录，并展示轮询、失败、重连、心跳和最近快照健康状态。
- 保留原 `ac_mesh_link_refresh` 人工一次性刷新；已有无人值守 Poller 时“立即刷新”改为复用常驻
  会话并返回同一 Task。多 AC 快照按控制器独立去重，暂停深采时 Poller 继续；正常停止新增
  `STOPPING_AC_POLLER` 阶段，Backend 重启恢复使用新 Worker/Task 但延用逻辑 `poll_session_id`。
- 修复 Windows 正式安装包的冻结 Backend 未收集 `tzdata`，导致 `Asia/Shanghai` 无法加载并使无人值守 `/status` 返回 HTTP 500 的问题；`tzdata` 现作为正式运行依赖进入批准分发包、NOTICE、SBOM 和 PyInstaller 标准 hook，包级 smoke 会在 `PYTHONTZPATH=""` 的隔离数据根中连续两次请求真实冻结 `/status` 并要求 HTTP 200。
- 修复已有运行产生 daily Ping 汇总后，数据库索引字段被直接送入严格 API DTO，导致“长 Ping”请求失败的问题；持久化汇总现在按页面契约投影。同时兼容旧运行记录中的小写状态和非对象摘要，避免“运行状态”请求失败，且不修改或删除历史数据。
- 修复打包环境中任一无人值守接口失败会导致整页数据被丢弃、设置标签完全空白的问题：状态、配置、列车、Ping、时间轴、归档和健康数据改为独立加载，保留成功结果并显示失败项与重试入口；运行状态未加载时不再误显示为“未启用”，后台初始化失败会返回明确错误类型。
- 完成无人值守可用性收口：主页面状态、事件、严重级别、位置匹配、深采覆盖和归档状态统一映射为中文；时间轴以设备清单中的 MR 名称和 CT/CW 为主显示，UUID 仅保留内部关联。
- Profile 新增局点级深采总开关和轻量监测模式，关闭后继续 AC、Fleet Ping、UDP Syslog、WMESH 解析和位置关联，不再新增 SSH 深度采集；默认时区改为 `Asia/Shanghai`，旧 `system` 自动兼容迁移。
- Fleet Ping 改为每目标激活后预热 10 秒，预热包仍写入 NDJSON 但不进入有效统计、丢包告警和时间关联；目标激活时间跨分片重建和 Backend 恢复持久化，真正移除后重加才重新预热。
- 长 Ping 页面新增逐包 RTT、成功/丢包、预热、位置未知、AP 切换和连续丢包区段可视化，支持 5 分钟、30 分钟、1 小时、自定义范围和自动刷新；Syslog 新增最近 30 分钟默认窗口、最大 500 条分页和多条件过滤。两类查询仅流式读取受管数据根内与时间范围相交的已登记文件，以有界内存保留当前页，并限制时间范围和点数。
- 正常停止与停止并归档新增持久化 `operation_id`、阶段、进度和结果摘要。只有 fping、UDP 线程、监听端口可重新绑定、队列和 OPEN 文件全部安全收尾后才完成；页面刷新和 Backend 重启可恢复进度，归档失败继续保留 active 原始数据。
- 无人值守新增第一阶段采集基础：从既有车载 MR 基础资料增量生成 CT/CW 列车清单，策略独立保存且设备变化不删除历史；全量 Ping 和 UDP WMESH 日志按 MR、按小时顺序写入数据根，关键事件、原始文件索引、boot session、Syslog 配置审计和健康事件批量入库。
- 新增有界 UDP Syslog 接收、WMESH 关键事件解析和来源隔离；无法匹配的消息写入独立未识别流，不误绑其他 MR。MR Ping 稳定后通过 `display version` 识别上电周期，再受控检查和补齐固定 H3C `info-center` 运行配置，不执行 `save`，停止无人值守也不主动删除设备配置。
- 修复无人值守 Syslog 配置的假成功和假失败风险：`display info-center` 作为 Information Center、loghost 和实际目标的权威来源，`current-configuration` 只验证两条 source 规则；Comware 省略默认 `info-center enable` 或 UDP 514 配置行时不再重复下发或误报 `CONFIG_VERIFY_FAILED`。写入仍逐条检查回显并执行配置前后复查，只有验证成功后才等待或激活首条日志。
- UDP Syslog 支持现场 H3C `%%10WMESH`、无毫秒时间和 `IFNET/3/PHY_UPDOWN` 格式；原始流保存来源、主机名、facility/severity、接收序号和安全编码原始字节。设备时钟偏差与突变独立标识，Info Center 本地缓冲覆盖不会被误报为 UDP 丢包。
- 页面新增设备清单同步、列车启用/置顶/优先级/深采策略、MR 配置检查、实时健康和原始文件入口；Syslog 服务器地址默认留空，必须显式配置后才会下发目标。
- 首次运行前即可从轨道交通基础资料显示列车与 CT/CW 端点并设置置顶；运行中资格刷新同步 `WAITING/OFFLINE/EXCLUDED`，且不覆盖已产生的采集结果。正线车辆详情回填实时/持久 Ping 统计、活动任务和最近 Session。
- 深度采集页复用生产调度器排序展示持久每日队列位置、当前调度优先级和选择原因；首次 AP 接入不再误记为切换，超出 AC/Ping 关联容差的丢包明确归为位置未知。
- 每日 ZIP 补齐完整 Ping 汇总和固定目录契约，成员哈希改为流式校验；活动 run 的立即开始保持幂等，READY 归档重复调用保持幂等且同一运行日封账后拒绝再次启动，损坏归档且无 active 原始数据时保留现场文件。保留期按局点配置时区计算。
- 无人值守设置新增 Windows 本机 IPv4 枚举、系统路由推荐和 UDP 端口占用检查，严格区分本机监听地址与 MR 日志回传地址；回传地址必须是当前本机单播地址，外部 NAT 只能经高级开关和二次确认保存，启动恢复也会重新校验。
- 站点来源支持 `-/_/.、:空格` 编号分隔符和可审计的两位无分隔符批量推断，按“规范站名 + 节点类型 + 路径”匹配既有正式站点；预览公开解析可信度与匹配依据，同名异号、同号异名及顺序冲突不再静默合并。站点和区间继续提供已匹配 AP 的特殊区域证据，但不能替代 AP MAC/Registry/稳定 ID 完成位置身份匹配。
- H3C 上电检查改为 `display clock -> display version -> display clock`，以设备时钟中点减 uptime 估算上电时间并保存时区、误差和重启原因；uptime 连续时 NTP 调时只记录 `CLOCK_JUMP`，解析失败明确标记 `LOCAL_FALLBACK`。
- `display info-center` 解析并展示全部日志主机。其他 IP 目标始终保留；同 IP 端口不一致标记 `TARGET_PORT_CONFLICT` 且自动检查保持只读，只有单台 MR 二次确认才允许修改并记录高风险审计。配置指纹包含排序后的全部目标和当前 managed target。

### 安装与业务数据根

- Windows 安装器继续使用 electron-builder NSIS，并将“程序安装位置”与“数据存放位置”彻底分离。业务数据目录独立保存局点数据库、MESH/MR 原始日志、采集文件、报告、备份和运行时文件；普通卸载不删除该目录或机器级数据根指针。
- 安装向导新增“选择 NetConsole 数据存放位置”页面。只允许非系统本地固定磁盘，检查目录可写、同目录文件重命名、SQLite 写锁和至少 10 GB 可用空间；含普通文件的目录会保留原文件并直接作为数据根，只有 NetConsole 必需路径发生真实类型冲突时才阻止，绝不自动追加 `NetConsoleData` 子目录。
- 安装、升级、修复统一使用 `HKLM\Software\NetConsole\DataRoot` 指向唯一数据根。开发 Electron、源码 Backend、打包验证和正式安装包共享该根；未配置时停止启动，不再按运行方式创建 Development、仓库或 LocalAppData 数据树。
- 修复全新安装的数据根校验顺序：安装器 Backend 在机器级指针写入前不再提前初始化运行日志或 `PathResolver`，可先完成候选根校验，再由安装器写入唯一 `DataRoot`；普通源码启动仍保持“未配置即失败”。
- 修复已有数据根因固定重命名目标残留而被误判“不支持安全重命名”：NSIS 与 Backend 均改用候选根内部的唯一探测文件，完成刷新、关闭、同目录重命名、回读和清理；失败按步骤和 Windows 错误码提示，不再要求删除或更换已有数据目录。
- 修复全新电脑安装后首次启动可能因 `storage-manifest.json` 初始化失败而退出：安装器现在在写入机器级 `DataRoot` 前由打包 Backend 原子初始化新根并验证 manifest，已有损坏或不兼容 manifest 保持原样并阻止发布指针；Backend 启动失败消息改用代码页无关的 ASCII JSON Unicode 转义，避免其他 Windows 中文环境显示乱码。
- 修复 Windows 空目录与含普通文件目录的互相矛盾判断：NSIS 在任何写入探测前逐项枚举，探测后不再按“目录非空”复检；打包 Backend 同步取消旧的“非空即拒绝”，只校验 `config/sites/runtime/agents/migrations/staging` 和 storage manifest 的真实路径冲突。所选路径直接使用，用户已有文件不删除、不改名、不覆盖。
- NSIS 构建显式固定为 Unicode，避免其他 Windows 区域设置下安装向导、路径校验和错误提示中的中文被按本地代码页误解码。
- 修复全新电脑选择尚不存在的 D/E 盘数据目录时被错误拒绝的问题：路径规范化改用不要求目录存在的 Win32 `GetFullPathNameW`，不会为校验提前创建目录；失败提示区分 Windows API、NSIS 参数和内部逻辑错误，不再把残留线程错误码误报为路径失败原因。新增实际编译运行的 Unicode NSIS 回归，覆盖不存在目录、中文路径、尾随反斜杠、非法字符和系统盘拒绝。
- 修复同版本安装包反复使用固定文件名、外层 NSIS 无法独立核对源码身份的问题：正式打包改为提交并推送后清理旧中间产物，生成带 Git short commit 的唯一安装包；数据根页面与 PE 版本资源写入 Installer commit/build ID，最终 EXE 内嵌本轮策略源码和身份清单。
- 新增最终 setup.exe 发布门：直接从 NSIS 制品复核 Unicode 类型、Installer/Backend/Frontend commit、策略源码哈希、新允许文案和旧阻止文案、生成时间及双次 SHA-256，并输出独立 release manifest。真实全新 Windows 的四种数据根安装、注册表和值守文件完整性仍须人工验收，自动门禁不宣称通过。
- 更改既有数据根时，安装器调用受管 Backend 在目标同级 staging 中复制和校验 SQLite 后原子发布，再更新机器级指针；旧根保留，不自动删除。迁移后的 storage manifest 会重绑定新根，避免首次启动因旧路径被拒绝。
- 自动测试必须显式使用 `D:\NetConsoleTestData\<run-id>`，不会读取机器级指针或真实业务根；隔离模式在设置页明确提示，不允许修改正式局点或数据根。

### 存储兼容与诊断

- `storage-manifest.json` 增加格式版本、数据根、创建/最近打开时间和安装标识，并继续保存 schema、最低应用版本和迁移信息。不可逆升级保留确认与备份边界，旧应用不会强行打开更高 schema。
- Backend 实例锁补充实例标识，开发版、正式版和 Electron 多窗口共用同一 Backend 写入权；健康检查返回当前数据根、活动局点和存储 schema 版本，便于现场核验。
- 旧局点 `devices.db` 的设备地址与设备分类字段迁移采用可恢复的幂等流程：先创建并校验 SQLite 备份，再在单事务中回填和建立索引；历史地址非法或重复时保留原库并返回局点、设备和迁移阶段诊断，不再生成空替代库。冻结 Backend smoke 同时验证迁移后列表 HTTP 200、重启不重复备份和结构化错误映射。

### 局点完整迁移与设备凭据

- 局点导出明确拆分为“完整迁移包”和“脱敏分享包”。最终 `format_version=4` 完整迁移包恢复为无需迁移密码的普通 ZIP，直接包含完整局点数据库及设备用户名、SSH/Telnet 密码、SNMP community 和隧道凭据；界面明确警告该包未加密，只能保存到可信位置。
- 脱敏分享包、现场采集包和采集回传包继续清除秘密并设置 `needs_reentry`。是否保留凭据只由包类型决定，不再因跨电脑导入而统一清除；旧 v1/v2 无凭据包保持兼容且不会伪造已被删除的密码。
- 完整包导入新局点和替换已有局点都直接使用包内凭据，不再提供 `credential_policy`，不生成 `payload.enc`，不向 Job 传递敏感 bootstrap。manifest、逐文件 SHA-256、ZIP 安全校验和 SQLite 完整性全部通过后才发布；替换发布或 Registry 更新失败时恢复原局点。
- 修复设备编辑的密码保存语义和旧字段兼容：留空保留原密码，输入新密码后同步正式 SSH 与旧 `username/password` 字段并复核，只有显式“清除已保存值”才删除；旧版误设 `needs_reentry` 但真实完整凭据仍存在时自动修正，真实秘密已丢失时继续要求重录。
- 普通设备列表、详情和编辑资料仍不返回秘密；本机 Electron 用户点击眼睛后，可通过 Desktop/`127.0.0.1`/短期会话保护接口读取单个已保存字段，关闭编辑器会清理 Renderer 中本次读取值。Server、远端主机或未认证会话均拒绝。

## v1.4.2 - 2026-07-24

### 轨道交通地面无人值守

- 新增独立“轨道交通 / 地面无人值守”页面和 Feature/API，按局点配置 07:00-23:00 默认运行窗口并支持跨午夜、暂停/继续、立即开始、正常停止和停止归档；页面或主窗口隐藏不影响 Backend 生命周期。
- 基于轨道交通基础资料和 AC Mesh-Link 精确身份新增正线分类，明确排除车辆段、停车场、存车线、出入段线和非主路径；同 AP 10 分钟后只暂停新深采，AC 异常按 120 秒宽限维持既有 Ping，不误判入段。
- 扩展 fping v5 单目标兼容接口为有界多目标分片，全车长 Ping 与深采轮换解耦，按小时保存毫秒样本并生成分钟、五分钟、AC 窗口、AP 停留段和每日汇总及时间关联。
- 新增持久每日覆盖队列、置顶/未采集/PARTIAL/次数/异常优先级和 Online MR 统一并发策略；默认 2 车/4 MR，自动模板强制关闭 iPerf 和会话级 fping，继续复用既有 Session 最终化与原子 ZIP。
- 新增每日 manifest 归档、ZIP 成员校验、原子发布、30 天详细保留、180 天汇总保留和重启恢复；正式 ZIP 与索引成功前绝不清理 active，失败明确保留原始数据。软件版本保持 `v1.4.2`。

### 工作区与桌面常驻

- 新增浏览器式工作区：主窗口与独立工作区窗口都支持标签打开、切换、关闭、固定、复制及“在新窗口打开”；设备详情与带稳定会话 ID 的 MESH 页面按资源身份隔离，普通导航复用已有标签。
- 新增受控窗口布局和标签恢复。恢复数据仅保存规范化内部路由、窗口布局和标签元数据；敏感 query、Token、密码、确认令牌和本机绝对路径会被过滤，损坏布局或多显示器越界安全降级。
- Windows 启动后创建通知区域图标。默认关闭主窗口只隐藏到托盘，Python Backend 和正在运行的业务任务继续运行；托盘菜单可恢复主窗口、新建工作区、打开任务中心，并显示 Backend 与当前局点状态。
- 系统设置新增“关闭主窗口后继续驻留通知区域”开关，托盘菜单与所有窗口同步。只有“退出 NetConsole”执行完整受控退出；托盘不可用时关闭主窗口不隐藏，避免留下无法恢复的后台进程。

### 界面与局点

- 主窗口顶部新增全局“当前局点”入口，直接读取现有局点 Registry 的真实显示名称；首次加载、未选择和读取失败均有明确状态，长名称自动省略并保留完整提示。
- 点击当前局点可进入现有“系统设置 → 局点与数据管理”并自动定位、短暂高亮目标区域；Backend 重启或局点切换期间清除旧名称，恢复后重新读取真实当前局点，不新增局点状态或切换机制。
- 局点数据包扩展为完整迁移包、现场采集包和采集回传包；跨电脑增量同步使用稳定局点 UUID、现场基准、文件 SHA-256 和来源电脑 ID 校验同一局点，不以局点名称或本地自增 ID 猜测关联。
- 采集回传包导入先预检文件、任务和数据库记录，冲突由用户逐项选择本机或回传值；文件按哈希追加，任务按稳定任务/事件 ID 合并，设备、FIT-AP 和 AP 记录仅在具有稳定 UUID 时执行三方字段合并。
- 合并前自动创建数据库恢复快照，失败时恢复主库；删除请求只进入审计而不自动执行，旧基础资料等缺少稳定身份的记录保持本机数据并列为未支持项。
- 正式 Electron 包改为固定生产功能集：不再显示或请求功能配置，包内基线缺失/损坏时回退稳定 Registry 默认；系统设置、局点管理、任务中心和日志不再受 customer profile、本地 override 或 `client_package` 误关影响。
- 正式生产基线补齐设备写入/采集/导入导出、设备与文件桌面动作、SFTP 浏览下载、列车在线、Online MR 分析、MESH 导入/报告和轨交任务控制；构建与 Electron package smoke 会拒绝缺少必要生产能力的包，internal/development 项仍保持关闭。
- v1.4.2 的普通局点包新增非秘密凭据重录状态：导出清空密码、SNMP community 和隧道密码，导入后设备明确显示 `needs_reentry`，连接任务在创建前阻断；v1.4.3 已将该行为限定为脱敏/现场/回传和旧无凭据包，并新增未加密、包含真实凭据的 v4 完整迁移包。本机数据库凭据存储格式仍保持不变。
- 修复 Worker UTF-8 JSONL 在汉字多字节中间分块时被 `errors="replace"` 提前破坏的问题；stdout/stderr 使用增量解码，新任务消息、progress、log 和 finished 保持 Unicode，旧历史中的 U+FFFD 只提示不可恢复而不猜测改写。
- 系统设置新增正式包环境自检，覆盖 Backend/构建标识/生产 Feature policy/局点/数据根/任务库/设备库/凭据状态/fping/iPerf3/Electron Bridge，并用真实 REST 与任务 WebSocket 中文探针验证端到端 Unicode。
- 局点切换改为先核对真实任务宿主：终态历史、死 PID 和无宿主残留任务不再永久阻塞；真实活动任务返回名称、状态和 ID，并可从设置页直接打开任务中心。Backend health ready 后先完成 IPC 再刷新 Renderer，重启失败会恢复原局点并解除按钮 loading。

### 轨道交通基础资料

- 站点表新增解锁态行选择、批量删除预检、来源覆盖、重复站点合并和顺序冲突分组处理。覆盖保留正式 `id/node_uid` 与人工字段；合并在同一事务迁移区间、轨旁 AP、规划和节点 UID 引用，区间自环或结构冲突会阻断并完整回滚。设备来源预览按候选选择处理策略，规范同源命中多条正式站点时优先建议合并而非重复新增。
- 明确分离 AC 当前真实 FIT-AP 名称与项目点位编号；轨旁 AP 表格、基础资料 XLSX 导出和 `AP名称编号` 导入映射均按独立字段处理。FIT-AP 联动改为规范化 MAC 唯一匹配，重复 MAC 不自动选择。
- 新增“导出重命名命令”任务，按点位编号生成受控 `wlan rename-ap` TXT Artifact，支持未保存草稿选择、跳过原因和冲突阻断；仅导出不执行，不附加保存、重启或删除命令。
- AP 点表导入以“轨道交通 / 基础资料”的“轨旁 AP”标签页为正式闭环，AC 管理移除旧 AP 元数据导入入口；新增 `ap_switch_port_point_table`（AP 交换机端口点表）识别，支持 `室内交换机`、`接口名称`、带编号站点规范化和区间末尾上下行提取。
- AP 交换机端口点表允许缺少里程，按 MAC 新增或合并轨旁 AP，导入空字段不清除已有里程/备注，`AP名称=MAC` 不覆盖正式名称，MAC 为 `-` 的空端口行作为非阻断项跳过；预览显示工作表、区间、无区间、缺少里程和占位统计。
- 轨旁 AP 的线路方向改为按正式区间结构化方向自动推导，当前局点默认“上行=右线、下行=左线”；映射保存在局点元数据并支持反转。主表继续隐藏线路方向，但数据库、基础资料导出、导入预览和数据质量分析仍保留；人工、导入及旧非空值不会被静默覆盖，冲突进入非阻断提示。
- “轨旁 AP”新增标准 XLSX 模板、当前数据导出、标签页内导入预览和受控 Artifact 下载；锁定时仍可预览，解锁后只应用到编辑草稿，最终继续由页面右上角统一保存。规划标签同步统一为“下载模板 / 导入并预览 / 导出当前 / 新增 / 删除”，补齐 `trackside_ap_plan` Artifact source、字段说明工作表、草稿导出和完成后的下载入口。
- 修通桌面端线路站点模板下载白名单和真实文件保存链路；模板升级为线路参数、线路节点、区间配置、字段说明四个工作表，兼容旧三表模板，导入预览只进入当前草稿，正式导出明确排除未保存修改。
- 站点新增多选轨道设施、中心里程和端点延伸字段；MAIN 新普通站默认地下/岛式但不覆盖已有明确结构，旧 `turnback_type` 继续兼容映射并保存在原 `raw_payload_json` 边界内。
- 新增基于当前草稿的双向区间生成预览，使用稳定节点身份和 `generation_key`，下行名称保持物理低序站对而起终节点反向；MAIN 两端使用不同端点身份生成四个延伸方向，支持逐项取消。
- 自动生成只更新匹配的自动区间，人工区间受保护，过期区间默认保留；AP 数量和里程范围继续按轨旁 AP 正式归属实时统计，模板导入值被忽略。
- 自动区间在基础资料解锁后允许编辑，并按字段记录人工调整；再次生成时保留人工值，支持在草稿内恢复自动建议值。端点延伸区间按线路低序端/高序端固定物理节点顺序，正式字段只保存“端点”，下拉辅助说明不再写入数据库。
- 区间改名继续在同一事务内级联轨旁 AP 引用；区间名称和结构化起止节点同步后，由统一推导服务只更新空值或 `section_direction` 自动来源的 AP 线路方向，人工及历史值保持并在冲突时提示。
- 区间新增独立物理里程范围，按站台中心里程和端点规则为上下行生成相同的 `0–152 m`、`152–1801 m` 或 `45574+ m`；开放终点不伪造数值，缺失/重复/反向里程进入生成预览提示。物理范围与 AP 实际里程统计分离，支持草稿人工覆盖、恢复自动值、metadata 持久化及新旧模板兼容往返。
- 明确车载 MR 的固定物理语义：`MR-CT` 固定为 `CT / 1车厢端`，`MR-CW` 固定为 `CW / 6车厢端`；基础资料新增 `mr_position_code`、`physical_end`、`car_number` 和站序递增方向头端基准 `increasing_direction_leading_end`。
- 新增独立运行端位计算模型，按实际站序方向、编组方向基准和 MR 物理端位计算“行驶方向头端 / 行驶方向尾端”；折返过渡期间暂不判定，RSSI 信号模型不用于静默交换 CT/CW。
- 当前版本先完成数据模型、基础资料展示和计算规则；完整行程重建、折返识别、双端联合分析及配置/信号冲突告警仍未接入。

### MR/Mesh 图表

- 修复轨旁信号图在降采样连续折线上错误显示“当前时刻无有效采样”的问题：前端缓存一次性建立真实曲线覆盖区间，指针仅在连续线段内吸附到最近的已返回真实帧；遇到断线、空 RSSI、run 切换或范围外时隐藏提示，不跨缺口、不插值、不伪造采样时间。
- 轨旁 Tooltip 改为独立 Vue 浮层并按图表实际可用高度展示，ACTIVE/STANDBY、AP/Radio、轨旁/MR RSSI、站点/区间和主链持续时间保持完整排版；上方全部 ACTIVE 主链路 Tooltip 保持原业务格式。
- 新增“固定查看”轨旁链路详情面板，冻结当前真实 frame 的全部主备链路，支持独立滚动、范围外提示、AP 选择和 Esc 优先关闭；移动指针、缩放和切换对比/专注布局不会改变固定内容，也不会触发图表重建或重新请求。
- 优化大规模轨旁序列颜色：同帧、相邻帧、run 重叠和短间隔冲突序列使用稳定冲突感知配色，曲线、Tooltip、当前范围 AP 和固定详情共用同一颜色表。
- MR 原始 MESH 日志分析页启用单实例受控路由缓存：离开页面仅暂停轮询、Observer 和图表交互，返回后恢复原会话、Tab、时间轴、AP 选择、固定详情与滚动位置，并只对可见图表执行 resize；已加载的主链图、轨旁图和 series cache 不再重复请求、重建或释放。
- 主窗口新增浏览器式已打开页面标签栏，Dashboard 固定且不可关闭，普通业务页支持关闭当前、其他、右侧和全部可关闭标签；MESH 标签离开后持续可见，点击直接恢复同一缓存实例，只有关闭标签才释放图表、轮询、Observer 和轨旁 series cache。

### 车载 MR 收集分析

- 会话选择、刷新、重新解析、打开本地目录、生成 XLSX、任务窗口和删除统一收敛到页面顶部；会话表格与选择器同步当前行，底部重复报告卡片已移除，业务表按窗口剩余高度展示。
- 新增 Electron 专用会话位置动作：Renderer 只提交稳定 `session_id`，Main 通过受管回环后端解析正式包、raw、会话目录或关联报告，不向 Renderer 暴露路径，也不接受任意路径、URL 或命令。
- 新增后台会话删除任务，与解析、报告共享会话资源锁；删除前二次确认并拒绝活动会话，目录先原子隔离、数据库事务失败时自动恢复，后续文件清理失败返回部分成功，不删除 Agent 远端包、外部导入源或其他会话。

### 稳定性与性能

- 轨旁指针更新、Tooltip 和固定详情的打开、滚动、关闭不调用 ECharts `setOption/clear/resize/dispose`，不重建 series cache、不改变共享 viewport；真实 Electron Canvas 画像中无清空像素、Renderer/GPU/Utility 子进程退出或持续 Heap 增长。
- Windows 正式目录包固定生成 `NetConsole.exe`，package smoke 直接读取 Electron Builder 的 `build.win.executableName`，配置缺失时立即失败，避免产品显示名与正式 EXE 名称再次漂移。
- PyInstaller `NetConsoleBackend.exe` 明确保持为 Electron 受管后端；冻结环境无参数运行时记录日志、显示原生提示并返回非零状态，不再误入源码 Electron 开发链。品牌 ICO 同步补齐 256px 层，目录包 smoke 与 NSIS 安装包构建已通过。
- 软件版本升级到 `v1.4.2`，同步 Electron 打包版本、窗口标题、Web Shell、发布文档和内置更新日志。

## v1.4.1 - 2026-07-22

### 设备文件

- 设备文件页改为分阶段加载，设备列表和最近 20 条下载任务不再阻塞首屏；临时文件递归清理移到宿主启动后的后台线程，下载任务使用 SQL 组合过滤和批量事件读取。
- 恢复一次点击的受控 SFTP 流程：只在 SSH 已认证且 SFTP 子系统明确不可用时确认启用，主机密钥确认保留原连接意图，连接/认证/主机密钥/启用/重连/根目录错误使用稳定分类。
- 文件管理 WinSCP 动作默认在 Python 主进程传入 URL 编码的设备 SSH 密码，并复用受控 SFTP 实际成功目标；Web DTO、Electron IPC 与安全日志仍不含密码或认证 URL。

### AC / FIT-AP

- FIT-AP 资源页移除顶部说明框，补齐“固化新 AP”“开启 AP 远程登录”两项固定动作计划闭环；动作任务与资源刷新状态分离，并通过 AC 级 resource key 防止并发配置写入。
- 新增当前 AC/勾选 AP 范围的 OmniPeek 名称表预览与 Export Process `.nam` 导出，复用共享 MAC 推导、异常校验、Artifact 清单和任务恢复；设备管理车载 MR 默认不进入该入口。
- FIT-AP 行右键菜单新增桌面版受控外部终端，复用系统外部终端程序路径设置，并固定以 Telnet 23 直连 AP IP；不再提供 FIT-AP 登录配置、SSH、端口、用户名或密码输入，也不查询设备管理中的同 IP 记录。Browser/Server、离线/无 IP/未配置终端程序场景失败关闭，API 不接受可执行文件、参数、协议、端口、用户名或密码。
- FIT-AP 详情光衰区域新增 AP 侧收光、交换机侧收光和 Tx Power 独立状态透传；当前值按真实分侧判定着色，避免整体告警把正常 AP Rx 或未判定 Tx Power 一起标红。
- 光衰异常说明补充分侧来源和真实收光数值，数据过期时继续保留状态但不计为当前异常。
- 已知安全收口项：动作页面未渲染或持久化 `confirm_token`，但当前计划 DTO 仍将其返回 Renderer 并由确认请求回传；后续需移出前端可见数据边界。

### 设备管理

- 未保存表单连接测试改用一次性内存凭据，只在 Worker 启动时消费并清零；任务参数、结果和日志不保存密码或 SNMP 团体字。连接过程补充分阶段进度、耗时和稳定失败分类，便于区分地址解析、端口拒绝、握手、认证和跳板机问题。

### 车内通信检测

- 车内通信检测页改为结构化业务表查询，“无线统计”不再走旧指标接口。
- 修复当前会话回落与业务表分页链路，未生成 parsed 数据库时仍可继续查看原始日志和已结构化业务区。
- 列车列表改用 `/train-communication/trains`，合并基础资料、点表和车载 MR 所属列车；`/online` 继续服务真正需要在线过滤的页面。
- 增加统一列车身份规范化，`列车01`、`01车`、`01`、`1`、`train-01`、`train:01` 和 `LC01` 等常见格式会归并到同一 `canonical_train_id`，用于在线状态、点表、拓扑和诊断结果匹配。
- 点表管理完成“生成预览 -> 保存点表 -> 原子替换 -> 重新读取 revision -> 通知父页面 -> 刷新拓扑 -> 允许开始检测”的闭环；当前列车无点表时可直接生成六节点骨架，MR 节点优先绑定正式 CT/TC MR。
- 解除在线状态硬门槛：没有快照、数据过期或双端离线时仍可按有效点表提交任务；AC/Mesh-Link 只作为辅助信息，真实结论继续由点表节点 SSH/Ping、VRRP 和跨 TC 检测给出。
- 软件版本同步升级到 `v1.4.1`，Electron 打包版本与发布入口保持一致。

### 轨道交通基础资料

- 完成线路与站点基础信息第一阶段：总览新增主线路径、站序递增/递减方向、站点来源分组和固定来源字段；站点模型扩展来源值/来源键、节点类型、路径、方向参与、结构、站台、端点、折返、启用和来源状态，继续复用 `__base_station__`/`raw_payload_json` 兼容旧 AP 派生站点。
- 新增设备管理站点来源只读预览，只读取当前局点中设备分组名精确为“车站”的 `devices.station` 字段；设备名称、系统名、位置、地址、设备类型和 IP 不参与站点识别。相同 station 合并统计来源设备数，空 station 只返回警告，停车场/车辆段默认不加入主线路径。
- 新增站点基础资料 XLSX 模板下载、导入预览和当前导出，模板包含线路参数、线路节点和字段说明。设备来源预览和模板预览都只应用到前端草稿，最终仍通过全局 `validate` + `changes`、`base_revision` 和单事务保存；来源消失只标 `stale`，不删除站点，不修改 `devices/device_groups`，也不覆盖结构、站台、顺序、折返和备注等人工字段。

### 配置采集与任务中心

- 修复配置快照勾选状态与实际对比输入脱节：同一设备勾选恰好两条快照时直接形成左右对比对；超过两条只禁用对比，不影响批量导出和删除；切换设备、类型或刷新后不复用不可见勾选。
- 配置差异默认升级为按需加载的 Monaco 只读视图，支持并排/内联、自动换行、主题切换和基于后台结构化行的上一处/下一处导航；原双栏明细、筛选、后台摘要和 Artifact 保留。空/相同配置使用显式结果状态，初始化失败或超大配置会提示并降级到结构化明细；Web 构建只携带本地基础 Editor Worker。
- 轨旁 AP 光衰任务详情增加独立业务结果、成功/失败/跳过数量和原因展示，调度 `COMPLETED` 不再在详情中等同业务全部成功。任务列表和顶部警告计数尚未通用消费业务结果，仍可能漏标部分成功，列为后续代码缺口。

### MR/Mesh 性能

- MESH 链路、ACTIVE 点和切换事件补充兼容旧库的查询索引，链路明细批量读取改用稳定顺序的 keyset 分页，避免深分页随数据量增长反复扫描；业务字段、主备链和 Radio 语义保持不变。
- 纠正“轨旁信号图”曾被实现为 ACTIVE-only 主链图的问题：现在按完整采样帧返回全部真实 ACTIVE/STANDBY 轨旁链路，角色作为点属性，同一物理 AP/Peer/Radio 主备切换时保持同一图例、颜色和连续区段；按 frame 降采样会完整保留选中时刻的所有链路，并分别报告 frame、主备链路点、序列、存在区段、角色切换和缺失轨旁信号统计。轨旁专用只读查询不再为 10 万级行构造未消费的 synthetic metrics，AP 位置快照也改为一次性轻量读取。
- 轨旁图移除每点携带完整 `meta/seriesMeta/points` 的递归引用，改为浅层原始 payload、数字元组和外部只读索引；会话/来源/Radio 切换会取消旧请求并释放旧图与缓存。Electron 增加带会话、规模、heap 和渲染阶段的严格 workload 诊断，Renderer 与 GPU/Utility 退出分开记录，并为轨旁图提供不自动重载的进程内安全恢复。
- RSSI 分析新增“对比 / 主链 / 轨旁”三种工作区布局；对比模式在一份实际可用高度内上下展示两图并支持可拖分隔条，专注模式保留隐藏图实例、数据缓存和共享时间视口，布局切换只触发 ECharts resize，不重新查询或重建 series。
- RSSI 对比工作区改为按宿主顶部位置占满剩余视口，页面标题、来源、告警和统计在 RSSI 模式中自动紧凑；上下 pane 默认 50/50 且只允许 35%～65%，2K 每 pane 最低 400px、较矮窗口最低 320px，不足时由工作区内部滚动。“沉浸对比”保留左侧导航与一行工具栏，只通过 resize 放大两图，不重新请求、重建或销毁图表。
- 修正离线 MESH RSSI 图错误标注为 `dBm`：全部 ACTIVE 主链路与轨旁信号图纵轴统一显示 `RSSI`，Tooltip 保留设备日志原始数值且不追加单位，不进行正负号转换。
- 轨旁信号图默认隐藏数百条 AP/Radio 全量图例并回收底部空间；点击真实采样点可查看 AP 名称、AP MAC、Radio 和该点轨旁 RSSI，可选范围列表只显示当前时间窗口内有采样的序列并使用二分检索，内部物理射频和链路标识不再出现在图表界面。

### Online MR 实时收集

- Online MR 分析页业务表改为 `main_link`、`link_detail`、`channel_busy`、`switch_history`、`switch_realtime`、`interface_rate`、`fping_1s`、`iperf` 和 `diagnostics` 固定 key；旧 `mesh_link`、`mesh_detail` 仅作为短期 API 入参兼容别名，`radio_statistics` 不再作为独立业务表公开。
- 新生成的 Online MR 解析业务库使用 `online_mr_business_tables_v10_peer_identity_fields` schema，主链路样本持久化统一 AP Identity 对 Peer MAC/BSSID 的精确解析结果，包括 AP MAC、Peer Radio、状态、来源、规则和原因；旧版解析库按增量补列兼容升级，shadow 读取保持只读；业务表、指标维度和切换 RSSI API 仍不返回 raw/source 文件路径或行号字段，原始日志继续保留在会话 `raw/` 目录并通过原始日志页查看。
- Online MR 分析页的会话历史表增加行级“打开本地目录”和“删除”操作，顶部保留当前会话动作；行级删除继续复用统一确认、后台任务、资源锁和删除后相邻会话选择逻辑。
- 分析页页签和列名同步为主链路信息、链路明细、主链路切换历史、主链路切换日志、接口速率、fping 1s 聚合和打流测试，前端类型改为按业务表 key 约束返回行结构。

## v1.4.0 - 2026-07-21

### 设备管理与车载 MR

- 设备类型正式增加 `MR`，车载 MR 归一化为 `mobile_router` 并使用独立 H3C/Comware 只读设备详情 Profile；历史误存为 `Cloud-AP` 的“车载-MR”分组设备仅在名称符合 `列车<编号>-MR-CT/CW` 时受控迁移为 `MR`，迁移前自动备份当前局点数据库，真实 Cloud-AP 继续失败关闭。
- 设备管理批量更新详情增加确认、独立 loading、重复提交保护和即时提交提示，提交成功后继续打开统一任务窗口；CSV 模板、导入、筛选、新建/编辑和 Demo 数据同步支持 `MR`。

### Mesh 原始日志分析

- 轨旁 AP 业务页与光衰更新动作进入客户包默认启用；旧运行时 feature 文件中的历史默认关闭状态会被窄迁移为启用，不重置其他 Feature 配置。更新全部、更新站点和更新 AP 继续复用正式 Job Center 与 `collect_trackside_optical()`，单 AP 更新改为 UUID/MAC/名称交叉校验且不再回退站点或全局。
- 新增统一 `MeshLinkAnalyzer` 入口，报告、主链路建链顺序和链路明细导出共享同一参数快照；默认基准时间 4000ms、切换阈值 10、维持链路 22、发现链路 4，首个主链路忽略建链信号阈值。
- 链路明细导出增加导出前参数配置、局点默认保存、PIS/CBTC 模板和“分析参数”Sheet，导出与综合报告记录同一组有效参数。
- 报告与来源列表增加派生报告删除，删除前必须确认且只清理 `outputs` 中的报告/sidecar/临时文件，原始 MESH 日志、parsed SQLite 和 catalog 保留。
- 修复 RSSI 图切换节点与降采样折线使用两套坐标的问题：有效切换采样点优先进入返回折线，超出请求点数时自动提高有效预算，超过 2,000 点安全上限时明确告警并按时间抽样；红色节点只使用同一折线点的时间和 `local_rssi`，缺失、`0`、异常或未对齐采样不再画成普通切换节点。

### Online MR 实时收集

- 实时页只展示活动 Task/Session Mapping 对应的唯一当前 Session，不再回退最近历史 Session，也不接受历史 `session_id` 路由；终态后立即清空，历史查询、解析和报告统一进入“车载 MR 收集分析”。
- 当前 Session、采集项、轻量 preview 和日志增长每 5 秒更新；采集项由 Python 按 30/120 秒阈值标记异常和采集中断，fping/iPerf 写入原子轻量快照。主链路 view/结构化 sample 缺失时仅解析 raw 尾部 128 KiB，原始日志展开后每 3 秒读取一次；H3C 正数 RSSI 幅值由 Python 规范化为负 dBm。
- 修复现场 `display wlan mesh-link` 字段块格式未进入轻量预览的问题：`Peer Name/Peer MAC/RSSI/BSSID/Interface/Link state/Online time` 可从 raw tail 识别 `Active(ax)`，站点未匹配时仍显示主链路、Peer MAC、接口、链路状态和 RSSI。
- 实时页合并“当前采集状态”和“文件增长明细”为一张表，并固定并列显示主链路原始日志与 fping v5 原始输出；其他日志仍可切换查看，展开后保持 3 秒 tail。
- LOCAL Worker 在 Session 创建后异步启动 fping/iPerf，提前记录 `startup_timeline` 阶段耗时；SSH collector 命令文本和顺序保持不变，启动失败时同步回收已启动的 Traffic 子任务。
- 增加 `REAL_DEVICE_TEST=true` 服务端保护：仅允许宁波12号线01车，fping 固定 1000/4000 ms，iPerf 固定本地回环 TCP 2 Mbps；本地 server 随采集生命周期托管，历史业务数据保持只追加、禁止清理或覆盖。

### 验证范围

- 已执行 Mesh Python 定向测试、Mesh Vue 视图测试、Ruff 和 Web 生产构建；真实设备、真实 Electron 窗口和正式业务数据未在本轮操作。
- 已执行 Online MR Query/Web Control/Traffic 定向 Python 测试、实时 Store/页面/控制组件 Vue 测试和 TypeScript 检查；真实 01 车结果以本轮现场验收记录为准。

## v1.3.9 - 2026-07-18

### MR 分析可用性修复

- MESH 离线分析表格改用跨日志稳定列偏好；Electron 通过受控 UI preference Bridge 持久化，Browser 保留本地 fallback。RSSI 图将切换时刻线与真实切换节点拆为独立开关，并增加来源/Radio/时间间隙严格分段的站点区间带和基于接收信号事实字段的安全 Tooltip。
- 移除 MESH 页面 AP 统计入口和请求；新增独立链路明细 Export Job。综合报告移除全量链路及全局 AP/Peer 聚合，新增逐参数展示报告覆盖、来源快照、局点配置和默认值的“分析参数与阈值”大表。
- 修复车载 MR 收集分析页中裸 `Search`/`Document` SVG 被全局样式放大、覆盖页面的问题；内联图标统一使用有界 `el-icon`，报告区限制为局部滚动的紧凑卡片。
- Online MR 会话详情不再依赖 parsed SQLite 成功：STOPPED、ABORTED、强停、partial、缺库、旧库或损坏库仍可查看 metadata、原始日志和采集日志；解析状态明确区分 `ready/missing/legacy/stale/unreadable/parsing`，报告仅在 `ready` 时进入 Export Process。
- Online MR 分析页增加请求 generation 与 AbortController，切换会话、局点或查询窗口时先清空指标、时间线、切换窗口、raw tail 和报告任务展示，迟到请求不能把旧会话曲线写回新会话。
- 恢复“解析当前会话、重新解析、强制重新解析、打开任务窗口”操作，继续复用现有 `online_mr_parse` Job Center handler；解析失败保留原始会话。
- MESH 查询按会话隔离旧 schema、缺表和损坏 SQLite；概览和会话列表不会再被单个旧库拖垮，缺少诊断表时异常数量显示为未知而非伪造 `0`，旧绝对路径失效时只读使用当前 MR parsed 目录同名结果。
- 新增受控 `mesh_schema_rebuild` Job：从受保护 raw 日志归档并重建派生数据库，原始日志不删除，失败或取消恢复旧索引与 parsed；页面各指标区独立降级，兼容区域、会话信息和原始来源继续可用。
- MESH 离线分析完成主链路建链顺序、完整链路明细、单 AP/全部 ACTIVE RSSI、空口 Tx/Rx Busy、切换点和全部经过时段图表闭环；同一采样点 STANDBY 备链严格按来源/时间/tag/Radio 匹配，图表和报告共享 AP 位置快照。
- 图表服务端按 Radio/时间窗口降采样并返回实际点数，切换事件索引优化后真实 34-CW ACTIVE 图约 3.3 秒、目标 1200 点；报告嵌入图硬上限 5000 点，完整业务 Sheet 不截断。报告支持显式 typed 临时分析参数，不写回来源或局点配置。
- MESH RSSI 与空口负载建立共享毫秒时间视口契约：Peer、切换线、切换节点、站点区间带、主题、窗口缩放和侧栏变化不再重置当前缩放。RSSI 可锁定当前时间范围并以相同 Radio、ACTIVE/Peer 模式、锚点和全部经过语义重新查询同期 TxBusy/RxBusy；两类图表使用独立响应状态，API 明确返回 requested/effective 与实际采样边界，切换会话或分析上下文自动解除锁定。正常持久化 Electron 的 `列车06-MR-CT / 6CTmeshlog.log` 人工点击验收仍待本机执行，自动化不替代该项。
- 收紧 MESH 详情界面：移除 Rate 原始值、Retry/Error 增量和异常摘要三个 Web 页签，主链路、链路明细、RSSI 与空口图按可视区域自适应，RSSI 二级 Tab 不再撑出中间空白；页面内任务结果改为紧凑摘要。
- Electron 任务中心改用独立 `/desktop/tasks` 精简布局并复用原 `JobCenterView/useTaskStore/Task API`；加载状态、交互就绪、超时、失败重试和主窗口回退均返回真实 IPC 结果，不再打开纯色空白子窗口。
- 修复 AC/FIT-AP 光衰统计将“AP 离线”错误作为告警前置条件的问题：在线 AP 的一般/严重光功率告警现在进入概览、异常列表、轨旁 AP 当前异常导出和报告；离线与光模块健康保持独立。当前异常按 AP 去重，明确“无光模块”不计入，24 小时过期样本保留历史但不作为实时正常或当前异常统计；详情页增加在线状态、光衰判定、告警等级和数据新鲜度。

### 本次验证

- Python 全量 `2236 passed, 1 skipped`；Vue 全量 `84` 个测试文件、`317` 项通过；Web TypeScript 与生产构建通过。
- 全仓 Ruff 通过；Electron-only 架构九门 `9/9` 通过且新增 finding 为 `0`；目录 README 门禁通过。
- 使用开发数据只读核验杭州地铁 4 号线 A/B 网与宁波地铁 12 号线共 22 个 Online MR 会话，覆盖 STOPPED、ABORTED、强停及 ready/legacy/missing parsed，基础详情失败为 `0`。宁波地铁 12 号线 `列车07-MR-CT` 旧 MESH 结果可读取 `113,954` 条链路并识别迁移后的 parsed 路径。
- Electron 亮色/暗色真实窗口截图和现场交互仍需本机人工确认；自动化结果不替代视觉验收。

### 在线列车车内通信检测

- 恢复点表驱动的固定六节点拓扑配置，增加点表缺失、无效、重复和 revision 冲突校验。
- 将点表维护和检测执行挂接到正式在线列车车地通信页面，并保留 Task Center 任务链路。
- 区分点表未配置、节点未检测、检测中、正常、异常和数据过期；IP-only 服务节点不再因缺少 `device_id` 被误报为未配置。
- 点表缺失或不完整时，VRRP 与跨 TC 状态统一显示为未配置。

### 局点与数据存储

- 修复软件运行日志三天保留失效：自动任务只处理 `runtime/logs` 固定白名单，按记录时间流式清除 72 小时前内容，malformed 行保留，失败不替换原文件；运行日志按跨天或 25 MB 轮转并支持跨文件分页/导出。自动提交增加同数据根单飞、成功后 24 小时节流和持续运行复查；缓存与临时文件只保留手工确认入口，局点业务 `logs/`、MESH/MR raw/parsed、报告和 Artifact 明确禁止自动清理。
- 新增 Legacy/Demo 局点只读审计、Task Center 审计任务和 `audit_sites` 维护命令；审计记录文件哈希、SQLite 完整性、业务数据及 Registry/bootstrap 引用。空壳回收改为 prepare/apply 二阶段，执行前复核 manifest，只移入带 tombstone 和配置备份的受控回收区；受控 Demo 通过当前 Schema、Repository 与 parser 在 staging 重建，不预置任务历史并强制小于 `50 MB`。`isolated_test` 继续拒绝上述持久写操作，真实数据回收和 Electron 人工验收需单独执行。
- 完成仓库根历史 `data/` 与正式开发数据根的 dry-run 对照：根目录仅含旧 `demo` 配置、SQLite 和瞬态 sidecar，所有正式目标均已存在且没有仅根端存在文件；旧副本按逐文件 SHA-256 清单移出仓库归档，未覆盖正式数据库。构建清理工具新增 `build-temporary` 固定白名单，只回收可重建的 `dist/_build/`，保留版本 Backend、Electron 和 Agent 交付目录。
- 修复 Codex、任务窗口和打包冒烟把临时数据根/`demo` 写入正式 Electron bootstrap 的问题：隔离运行现在同时使用独立 data root 与 `userData`，禁止局点/迁移/导入导出写操作，正式 bootstrap 在测试前后保持不变；新增无效临时引用拒绝、字节备份和显式维护修复命令，Python 环境失败不再影响存储状态。
- 新增 Electron 系统设置中的局点 Registry、稳定 `site_id`、中文显示名称、新建/切换和活动任务门禁。
- 新增全局数据根校验、staging 迁移、SQLite 完整性检查、旧数据保留和 Electron bootstrap 原子配置。
- 新增 `.ncsite` manifest/checksum 导出导入、凭据清洗、路径穿越/符号链接/压缩大小防护、替换前自动备份和失败恢复。
- 长操作统一进入 Task Center；真实设备和人工桌面点击验收仍待执行。

### Electron 功能对等

- 修复系统设置工具路径按钮在窄窗口和缩放场景下重叠的问题，统一为可换行的独立按钮组和字段级反馈；PuTTY 白名单新增大小写不敏感的 `putty64.exe`，同时保留 `putty.exe`，Electron Main、Python 保存和真实启动点继续拒绝其他程序。
- 统一任务窗口完成取消竞态、终态收敛、日志脱敏、Artifact 授权、受管下载、打开文件与定位目录闭环；任务子窗口保持单实例并可在加载失败或崩溃后安全重建，关闭窗口不停止后台任务。
- 设备管理完成真实 CRUD、凭据保持/替换/清除三态、导入预览、诊断与设备导出 Artifact、统一任务摘要以及 SecureCRT/Xshell/PuTTY 严格白名单桌面契约；真实设备连接和外部终端点击仍待现场验收。
- 新增设备快速详情抽屉与 `/devices/:deviceId` 完整详情页，共用 Device Detail Application/Query Service、分页 DTO/API 和 Vue presentation；开页只读最近快照、页签懒加载，刷新通过 Task Center 的 `device.inventory.collect`。当前命令执行只允许可执行 Profile 匹配的 H3C/Comware 交换机，H3C AC/MR 仅关联现有业务查询，Huawei/ZTE 与未知或未验证平台失败关闭。设备详情不提供独立 Health 契约；LLDP 公开 DTO/页面移除邻居能力和型号；接口移除入/出速率、错误统计及最后变化；光模块移除采集状态和阈值来源，正常状态不展示原因，异常原因继续中文显示并按后端严重性使用语义告警色；关联业务公开契约移除重复的 AC/AP、交换机、光模块严重性及 MR 会话字段。完整页按剩余视口高度伸展，抽屉继续限制独立滚动高度。被删除的公开字段不保留 DTO/TypeScript/API 别名或双读兼容；存储层本轮未改 schema，仍按各业务的现行事实字段读写。定向自动测试已通过，Electron 视觉交互和真实设备验收前状态保持 `IMPLEMENTED_UNVERIFIED / REAL_DEVICE_PENDING`。
- 设备详情的轨旁 AP 关联业务按后端光衰状态显示中文和语义颜色；光模块页与关联业务中的 `no_module` 统一为中性“无光模块”，不再把未安装模块的功率占位符标红或视作光衰异常。
- AC/FIT-AP 完成 AC 信息、资源、Radio、光衰、写操作、单 AP 深度更新、元数据导入/保存、历史查询和 AC Web 入口；光衰导航与重复 Tab 已并入 FIT-AP 资源，列默认按连接交换机和端口自然升序，站点缺失时只提供唯一 LLDP 交换机站点建议，未经人工保存不写库。Mesh-Link 对外契约硬删除链路状态/信道/带宽/AP 状态/光衰状态旧字段，改为展示轨旁 AP 室外侧和室内侧收光，不保留 API/TS fallback。普通更新与 verbose 深度更新保持分离，真实 AC/AP 验收仍待现场执行。
- 轨道交通按历史有效业务契约拆分车内点表、轨旁 AP 规划与业务、在线列车 CT/TC、连续采集、Online MR 实时/分析、强停恢复、离线 MESH 导入分析与报告，不再以只读聚合页代替业务闭环。轨旁 AP 业务表已改为内容居中、自动表格布局和通用接口简称，后续刷新保留上一次成功数据；光衰状态按 Python 严重性事实源中文化并着色。“无光”属于光衰异常，“无光模块”仅表示模块缺席，不计入异常数量或“仅光衰异常”筛选，并以中性状态色展示。新增的业务导出只通过 Export Process/Task Center/Artifact 执行，保留原 8 个业务 Sheet 与 `_netconsole_meta`，并统一 `A2` 冻结、筛选、居中和采样自动列宽。
- 轨道交通“基础资料”升级为默认锁定的统一维护入口：站点、区间、轨旁 AP、车载 MR 和轨旁 AP 规划共用数据库哈希 revision、Python 校验和单 SQLite 事务，保存失败保留修改，路由离开/刷新/锁定受未保存保护。独立规划页面、AC/轨交重复导航和 AC 资料页重复规划卡片已移除，旧路由重定向到基础资料规划页签；规划导入预览、导出和 Task Center 继续复用既有服务。基础资料父页面和规划页签建立草稿时统一把 Vue reactive DTO 转为普通对象，修复 `structuredClone` 抛出 `DataCloneError` 后页面立即回到锁定状态的问题。
- 轨道交通基础资料增加线路名称、项目类型、网络类型和备注的正式编辑入口；revision 同时覆盖 SQLite 与 `site_meta.json`，metadata 使用原子替换并在 SQLite 失败时补偿恢复，补偿失败会返回独立错误而不是静默吞掉。正常 `persistent` Electron 受管短期会话可显式启用当前局点写入；`isolated_test` 返回 `ISOLATED_TEST_READONLY` 并显示明确原因，普通 Server/浏览器默认仍拒绝。真实 Electron 已完成 MESH 菜单进入、解锁、站点/规划/列车页签控件启用和重新锁定验收；当前活动局点为宁波地铁 1 号线，按数据保护要求未切换局点，宁波地铁 12 号线真实保存与重启持久化仍待人工执行。
- MESH 派生库升级为 `meshlog_compact_v3_tagged_samples`，同一毫秒的日志序号进入样本唯一身份，避免多块数据被合并或误报多 Active；旧派生 schema 不在正式代码中兼容，新增默认 dry-run 的外部维护工具，从受保护 raw 显式重建并在失败时恢复旧派生数据。
- MESH ZIP 导入增加安全 preview、人工列车/端位/Profile 映射、独立 Job、隔离 Profile/SQLite 解析、Windows 原子目录提交和成功 manifest；真实 12 文件包完成 353,035 条记录解析与重复 SHA 幂等复验，manifest 和公开 DTO 均不暴露临时或服务端绝对路径。动态图新增本端/对端 Rate 原始值、后端计算的 Retry/Error 非负增量及切换前后 RSSI 事件散点，不再保留永久占位图。
- Online MR 分析页改用真实 Radio Statistics、历史/实时切换 RSSI 事件和按总量封顶的分页指标契约；保留旧 `/metrics` 列表响应，新增分析页专用 `/metric-page`，时间轴查询不再先全量读入。图表卸载时统一释放 ECharts、ResizeObserver、主题订阅和轮询；真实 MR 会话与现场设备时钟对齐仍待验收。
- 修复局点 Registry 只显示 `demo` 的问题：启动时幂等补登记已有的中文/历史局点目录，生成稳定内部 ID 并保留原目录；切换和 Backend 重启按 Registry 解析真实目录，不重命名、不重建旧局点数据库。
- 打通 MR 原始 MESH 日志正式导入闭环：导入弹窗从当前局点 VehicleMr 显式幂等准备内部归属，修复 500/200 分页不一致和双数据源互相拖垮；ZIP、LOG/GZ 与文件夹统一安全预览并自动匹配 CT/CW，确认后由 Job 原子归档、解析并返回新 Session。来源保存相对 raw/parsed 与 bundle provenance，主按钮只恢复/重建当前来源；真实 12 文件包复验 353,035 条解析记录、12/12 raw/parsed 与重复 SHA 幂等，宁波 1 号线 06/34 四个 missing 来源从现存 raw 修复为 ready。
- AC 管理下独立 Mesh-Link 在线监控已合并到“轨道交通 / 列车在线情况”：每列车一行聚合 CT/TC 两端 MR、当前轨旁 AP、MAC、Radio、RSSI、站点/区间/里程、方向、匹配状态、两侧收光和更新时间；综合状态、数据过期和匹配结论由 Python Query Service 返回。旧页面、Store、导航和页面 API Client 已删除，旧 URL 重定向；Parser、Repository、历史快照、raw、Query Service 和受控 `ac_mesh_link_refresh` Task 保留，底层旧 API 标记 deprecated。
- 在线列车车内通信检测收口为 TC1/TC2 固定六节点拓扑状态页，只保留节点/链路、VRRP、跨 TC、刷新和车内通信诊断 Task；移除本页的轨旁 AP、RSSI、fping/iPerf、光衰、Online MR、Agent、Mesh-Link 及综合统计入口。缺少 SW/SRV 关联或检测事实时明确显示“未配置/未检测”，不由 Vue 猜测正常状态；独立底层业务模块不删除。
- 配置采集完成真实采集/保存、跨设备快照选择、左右双栏差异、删除回滚、导出 Artifact、取消和恢复；文件管理完成本地/设备双栏、受控 SFTP、持久下载队列、重试/清理/恢复、MR 日志归档与导入。
- 设备文件下载完成 Qt 历史 SFTP 行为取证、主备地址/凭据复用、受控命令 Profile 和设备侧只读边界；新增应用内主机密钥首次信任/仅本次信任/密钥变更阻止、数据根下原子 known_hosts、结构化错误和下载页兼容重定向。SFTP 自动启用固定为独立 `config_write` 操作，仅在用户授权、SSH 登录成功、明确确认子系统不可用且命中 H3C Comware V7 精确 Profile 时进入统一任务链；交换机、无线 AC 和车载 MR 均保持 `REAL_DEVICE_PENDING`，Huawei/ZTE/未知版本失败关闭。全局确认统一收口到 `NcConfirmDialog/useConfirm`，外部终端密码传递使用 `SECURITY` 确认；自动启用、真实 SFTP、主机密钥和桌面动作仍待现场验收。
- 网络工具完成 Ping/fping/TCP、持续探测增量结果、iPerf、无线扫描分页/状态/详情和安全导出；命令参考完成实时搜索、共享任务窗口导出和取消收敛。
- 系统设置整合主题、语言、工具路径、中央功能 profile、预览和原子保存；应用日志与安全维护完成日志展示、脱敏、受控清理、取消、日志/许可证导出及 Artifact 闭环，不再保留第二套独立功能开关页面。

### 桌面与发布

- 建立并完成全局表格与字段展示契约：新增强类型 `NcDataTable`、真实文本测量、字段类型宽度基线、稳定抽样、防抖、跨页宽度保持、手工列宽和按用户/路由/表格/语言隔离的视图偏好；强制 `baseWidth >= headerRequiredWidth`，容器不足时使用表格内部横向滚动。容器更宽时按 `priority/normal/fill` 和最大宽度分配剩余空间，状态、时间、操作与固定列保持边界，全部列达到最大值后列组居中；`ResizeObserver` 负责侧栏、窗口、抽屉、字体和语言变化后的重算。设备管理已显式配置站点、系统名、分组和地址的业务权重，固定名称列继续按内容基线计算。当前清单登记的 77 张标准表格均继承公共策略，旧表基线为 0，UI Guard 阻止页面自行测宽、平均分配或限制百分比宽度；真实业务页截图基线、中英文/浅深主题组合及 Electron 人工视觉验收仍待执行，不能据此宣称人工视觉验收完成。
- 统一 Vue/Electron 全局主题：浅色、深色和跟随系统现在同时驱动侧栏、顶部栏、内容区、Element Plus 浮层与 ECharts，不再默认固定深色侧栏；系统设置仍是唯一持久化来源。Renderer 只通过严格单向 IPC 报告解析后的 `light|dark`，Electron Main 只映射预定义窗口背景，不能接收任意颜色或窗口参数。历史页面状态色已收口到语义 Token；Guard 已收窄 `--nc-text-primary` 被误判为状态色的规则并增加单元测试。Electron 多尺寸/多缩放人工视觉验收仍为 `PENDING`，自动测试不代表视觉通过。
- 将 Windows x64 iPerf3 运行包升级并固定为用户提供的 `ar51an/iperf3-win-builds` 3.21 `win64-dynamic-auth`，补齐发行来源、四文件 SHA-256、GPLv3/LGPLv3/链接例外及 Cygwin 3.6.7-1 对应源码方案；fping 5.5/Cygwin 3.6.9-1 同步归档实际 ICMP 兼容补丁、构建配方、完整许可证与精确对应源码。Electron 与 Agent 打包复制前后只校验并复制仓库本地白名单工具，拒绝联网补齐、同名替换、来源篡改和额外文件；旧 3.20 来源不匹配文件不再保留。
- 新增 `pnpm dev:codex` 本机受控调试链：Electron Main 继续持有唯一 FastAPI 生命周期，Vite/FastAPI 固定绑定 `127.0.0.1:5173/8000`，每次启动生成短期 Session 与系统临时数据根；浏览器 Vue 可复用正式 REST、WebSocket 和下载契约。新增鉴权、回环限定且路径脱敏的 `/api/dev/runtime-status`；生产 Electron 不注册该接口、不接受固定开发端口，也不暴露令牌、OpenAPI 或 DevTools。
- 建立首个版本化网络设备命令 Profile：`device.inventory.collect` 以稳定 Operation/step/parser/DTO contract 接管 H3C/Comware 交换机详情采集，保持原命令原文、顺序与失败继续语义；Huawei/ZTE 和未知角色/平台失败关闭，真实设备仍待验收。
- 生产 Electron Backend 不再注册 `/docs`、`/redoc` 或 `/openapi.json`，开发诊断 Server 仍可提供 OpenAPI；生产 BrowserWindow 显式关闭 DevTools，开发 Vite 保持可用。主任务窗口与任务子窗口统一使用同一开发状态，不再读取错误的环境变量。
- 新增构建产物安全回收脚本：严格白名单、默认 dry-run、拒绝路径逃逸和符号链接；已按用户授权回收仓库 `dist/v1.3.8` 历史 Qt 临时终版 9,804 个文件（约 2.63 GB），未触碰 v1.3.9、Electron 构建或业务数据。
- Electron 启动链新增单调时钟时间线，区分状态页、Backend handshake/health、Vue mounted 和真实 interactive；Desktop 历史任务及 Agent/Traffic/File 恢复移出首屏关键路径，Netmiko/OpenPyXL 改为首次真实使用时加载。连续两次源码冒烟的可交互时间为 1991.2 ms 和 2068.2 ms，相对同口径 2926.8 ms 基线中位改善 30.6%。
- 源码开发数据根迁至 `%LOCALAPPDATA%\NetConsole\Development`，打包态使用 `%LOCALAPPDATA%\NetConsole`；Electron 明确向 Backend 传递运行模式和数据根，拒绝仓库/安装目录内写入。历史 `.local/data`、`.local/runtime` 与根 `data` 已通过无覆盖、哈希和 SQLite Backup API 迁移，冲突保留，明确测试残留按白名单清理。
- 删除 Python 启动壳中的 Qt Shell、Qt capability probe、旧 `--web-shell` 和提权 Qt 子入口；无参数 `main.py` 作为 PyCharm/源码开发入口启动项目本地 Electron 编排链，正式桌面生命周期仍统一由 Electron Main 管理。打包 Backend 使用内部 `--electron-backend` 分派受管 Runtime，源码 `web/server` 仅保留回环开发诊断。
- Electron 开发编排不再依赖调用方提供全局 `pnpm`：项目本地 Electron 可作为 Node 运行时完成 typecheck、main/preload 构建、Vite 和 Electron 启停；无参数 `main.py` 自动传入当前 `.venv` Python，并保留端口与子进程清理门。
- SNMP Center、通用 MIB/OID 字典、版本化 MIB 归档、Trap/Poll/拓扑、通用查询与批量采集，以及无线勘测/热力图链已从活动产品、源码资源、Job/Export、依赖和发布内容中删除；Pillow 与 pysnmp 不再作为产品依赖。设备管理只保留 SNMP v1/v2c 只读连接测试和基础识别，网络工具无线扫描独立保留。
- E1 回收无调用的 `apps/desktop` Qt WebShell、包标记、`src/netconsole/ui` 与 Qt-only 运行测试；历史行为统一由 Git 和冻结迁移矩阵追溯。
- E10B 建立九个公开架构门和统一入口，覆盖分层、禁用依赖、Direct SQL、设备命令、UI 业务逻辑、移除功能、运行路径、孤儿模块与迁移映射。Direct SQL 已对 61 个文件精确分类且 `VIOLATION=0`；限时例外已由 42 条收敛为 38 条（Python 分层 14、孤儿候选 24、状态色 0），`check_ui_business_logic.py` 当前为 0 finding / 0 waived；目录门建立时 139 个维护目录 README 0 缺失。命令目录已登记 `device.inventory.collect` 和 `device.sftp.enable` 两个稳定 Operation；SFTP 自动启用已进入统一任务链，但 E11 命令平台、E12 API v1 以及 Electron/真实设备验收均不因本项提前完成。
- Electron main/preload 保持 sandbox、白名单 IPC、动态回环 FastAPI、会话令牌、下载退出屏障和受管 Python 生命周期；开发资源、生产资源和无效 Python 失败冒烟均通过且退出无 5173、Electron、Vite 或受管 Python 残留。
- Browser 模式只保留源码开发、联调和诊断；Electron 是唯一正式桌面产品。Qt 源码、运行时、入口、测试环境和发布链已经删除，历史行为仅通过 Git 与冻结迁移矩阵追溯，不得恢复为回退入口。
- 清理并归档阶段性 Codex 任务、worktree 和本地分支；CentOS 7、Windows Legacy 兼容包及旧 Qt 临时终版明确放弃，不进入 `main`。完整归档见 [Electron 对等迁移第二波归档](./archive/migrations/qt-to-electron/README.md)。

### 数据库

- 基于真实 `devices.db` 的 SQLite Backup 副本和 `EXPLAIN QUERY PLAN`，为设备接口/光模块/LLDP 历史及 FIT-AP 资源/Radio/LLDP/光衰历史增加 7 个幂等复合索引；典型 100 行查询由全表扫描和临时排序降至索引搜索。旧库副本迁移保持行数、通过 `quick_check`，未删除表、字段或业务数据；Task、Agent、Traffic、iPerf、Online MR 与 MESH 未发现需要强制 schema 修改的证据。
- 新建 `devices.db` 只创建设备 SNMP v1/v2c、端口、RO community、超时和重试字段；活动模型、DTO、API 与导入导出不提供 v3/RW/Context 旧字段别名、双读或 fallback。如需从历史库物理移除退役列，只能通过独立维护脚本备份后重建/迁移，不进入正式启动路径。

### 验证

- 2026-07-19 在本轮所有并行改动提交到最终 `main` 组合后执行一次必要全量门。Electron 多尺寸/多缩放人工视觉验收仍待执行。
- Python 全量运行结果为 2128 项通过、1 项跳过、1 项失败；唯一失败是设备详情 API 旧断言仍期待全字段空端口为 `no_light`，已按已确认产品规则改为 `no_module`，随后只定向复验设备详情 API/Query Service 16 项全部通过，未重复运行 Python 全量。`pip check` 通过。
- Vue：69 个测试文件、249 项测试通过，TypeScript 检查与生产构建通过。本轮未修改 Electron Main/Preload，按定向优先原则未重复执行 Electron 全量。
- 全仓 Ruff 通过；Electron-only 架构九门 `9/9` 通过且新增 finding 为 0；目录 README `145/145`、文档/目录质量测试 14 项通过。
- Electron `win-unpacked` Package Smoke、NSIS 1.3.9 安装器生成、系统临时目录静默安装、受管 Backend 启动冒烟与卸载通过；Agent Windows x64 完整构建、Go 全量测试及交付目录本地工具复验通过。

## v1.3.8 - 2026-07-12

### 本次修复

- 网络工具 Electron 页面收口重复入口：Traffic 独立承载 TCP 端口、fping 与 iPerf，小工具独立承载 IP 计算和五类 Ping，无线扫描新增正式路由并接入网卡/扫描源、过滤、启停、自动刷新、历史、Raw、详情和 CSV/XLSX Artifact。网络任务恢复统一消费 tasks store，不再用组件 `localStorage` 保存任务 ID；IPOP 已接系统设置与语义 Native Bridge，仍不开放任意程序启动。
- 命令说明开放正式 Feature 与导航，接入共享动态语言、统一任务窗口模块筛选、真实取消和安全 Markdown Artifact；网络工具、命令说明与日志维护任务均复用现有 Task Center 和 Electron 下载白名单，不建立第二套任务模型或路径接口。
- 应用日志与安全维护完成 Electron 真实闭环：安全清理支持 1～365 天、扫描后按类别选择和二次确认，Worker 只处理运行日志、页面缓存与临时目录白名单，删除前重新校验年龄和路径，并保护 Job/Export 协议、导入预览、数据库、raw 与正式报告；取消保留未处理文件，标准进度事件可恢复已处理、删除、失败和释放空间计数。日志 CSV 与开源许可真实 TXT/XLSX 复用公共 Export Process/Artifact，公开名不含 UUID 或服务端路径；日志展示和导出补齐密码、Token、Community、私网 IPv4/IPv6 与 Windows/UNC 路径脱敏。自动测试已完成，Electron 人工确认、取消、保存和重启恢复仍待验收。
- 文件管理按 Qt 双栏事实源完成 Electron 纵向闭环：本地/设备目录导航、分组筛选、受控 SFTP、明确确认的 H3C SFTP 准备、多选串行下载、TaskRepository 持久队列、取消/重试/清理/重启恢复、`.part` 清理、MR Mesh 日志归档与自动导入均接入永久 Service；设备文件使用 `fd1_*`，不伪装 Artifact。新增 `fda1_*` 一次性桌面动作和 Electron main 固定回环白名单，可打开受控目录并启动固定 WinSCP；Renderer 不接收路径、程序或凭据，Electron WinSCP 参数不含密码。自动验证通过后状态为 `IMPLEMENTED_UNVERIFIED`，真实 SFTP/MR、大文件异常和桌面点击仍待验收。
- 设备管理 Electron/Qt 对等整改继续收口：删除旧只读校验链，编辑改为真实保存并同步详情；秘密字段增加保持、替换、显式清除三态且不回显；新增/编辑表单连接测试现已默认启用并接通共享 Job Runtime，一次性临时密码只经 stdin 敏感 bootstrap 注入，已保存密码由 Worker 按 `device_uuid` 解析，Job 参数、Task 数据库、响应和日志均不保存明文；任务提供验证、凭据解析、连接、握手、认证、会话验证和安全终态，弹窗可查看结果、失败分类、耗时并打开统一任务窗口。CSV 导入增加已有主地址重复行预览及拒绝/跳过/仍新增策略；诊断下载生成含摘要、真实诊断文件和 manifest 的受控 ZIP Artifact；CSV（含/不含凭据）、模板、SecureCRT、OmniPeek 均由独立 Export Process 生成并通过 Electron 受管下载，成功保存后可使用已授权路径打开文件或定位目录；SecureCRT/Xshell/PuTTY 继续由严格 DTO 和白名单本机 Adapter 以 `shell=False` 启动。设备页面已移除私有 `sessionStorage` 任务记录并接入统一任务窗口；人工桌面与真实设备验收前状态保持 `IMPLEMENTED_UNVERIFIED / REAL_DEVICE_PENDING`。
- 配置采集中心按 Qt `ConfigCollectionCenterPage`、`ConfigLifecycleWorker/Service` 和 `ConfigDiffViewer` 实现 Electron 纵向链：纠正 `save force` 与 saved-configuration 快照语义，增加跨设备独立左右快照篮、“设备名 · 类型 · 时间”比较标题、共享 raw log 引用安全与删除前原子隔离/DB 失败恢复、直接 config Job handlers、双栏 added/removed/modified 差异与导航、真实 Export Process/Artifact、项目边界取消和检查点重启恢复，并以 Vue mount 测试覆盖采集/保存/删除/比较/导出/统一任务窗口；未修改数据库 schema，也未连接真实设备，状态保持 `IMPLEMENTED_UNVERIFIED`。
- 收口第一批 Web 对等整改：设备管理补齐受控 CRUD、导入导出与诊断，网络工具补齐 Ping/fping/TCP、无线扫描与 Artifact 导出，配置中心补齐历史删除、`save force`、报告和目录动作，文件管理补齐只读 SFTP 下载，AC/轨交补齐 AP 扩展、车内诊断、MESH 导入和报告闭环。所有新增高风险入口均独立 Feature Gate、默认关闭且仅完成 Fake 验收；Qt 页面继续保留，真实 AC/MR/无线硬件验收未开始。
- 修复 Electron 开发态文件管理、配置快照与 MESH Artifact 下载仍落入 Vite 固定 `127.0.0.1:8000` 的问题：三类入口统一使用 Runtime Adapter；Electron main 通过当前动态回环后端与内存令牌流式保存并原子替换，Browser 继续使用相对代理下载。主窗口新增同源及编码 `/api`/`/ws` 导航拦截、非桥接 Chromium 下载拒绝、Renderer/preload 故障状态与脱敏诊断。退出时先拒绝新下载、取消并等待在途写入清理；Python 在 Uvicorn 完全退出后发送 `shutdown_ack`，Main 再发送 `exit`，全部受管清理完成后 Electron 才退出。默认菜单、窗口标题和迁移期页脚同步收口。本轮未启动 Online MR 完整操作闭环迁移，Qt 仍是生产与回退入口；人工原生对话框与关闭残留仍需在本地主工作区点击验收。
- 新增可运行的 Electron Desktop 安全基础：复用唯一 Vue/FastAPI，使用 sandboxed 单文件 preload、白名单 IPC、动态回环 Python 后端、通过 stdin 传递的每次启动临时会话令牌与优雅退出控制管道；Vue 增加 Browser/Electron Runtime Adapter 和最小桌面状态区。当前处于 Electron 与 Qt 并行迁移阶段，只完成源码开发/生产资源模式；Electron 安装包、签名、升级、托盘与业务模块替换尚未完成。
- 启动架构第一阶段的 Launcher/WebHost 子项改为无 Qt Launcher：新增 `auto/qt/web/server`，完成轻量能力探测后创建唯一 FastAPI Core Runtime，再启动 Qt、本机浏览器或无 Shell Server；`web/server` 通用导入链不加载 PySide6，Qt WebConsoleHost 复用 Launcher 服务，普通启动增加单实例和启动诊断。Server 在远程鉴权完成前只允许回环绑定，Qt probe 使用不加载 FastAPI/Core 的轻量入口。旧 `--web-shell`、Qt 页面及提权网络管理入口继续兼容；Native Bridge、EmbeddedLayout 和旧 Qt 页面服务容器统一尚未完成。
- 补齐发布链遗漏的 `web_frontend_meta` 校验模块，继续强制核对 Web `index.html`、构建身份、构建时间和导航 schema，避免发布测试在收集阶段失败。
- 修复 Desktop WebHost 可能继续加载旧 Vue `dist` 的问题：源码/冻结模式使用明确资源边界，构建生成并校验前后端 build id；Web 导航改由统一 Registry 按固定模块顺序渲染，补齐深色子菜单、侧栏折叠、窄屏抽屉和最小可操作窗口，并建立 Qt/Web 功能对等矩阵。未完成页面仍不开放占位入口，Qt 页面继续保留。
- 完成 Online MR 阶段 5B-13B：在线列车通信 MR 详情新增独立 LOCAL/AGENT 页签，Desktop WebHost 以严格 `127.0.0.1`、短期会话、默认关闭开关和字段白名单接入单 Agent start/status/normal stop；远端 package 继续由正式下载器/Importer 收敛，不新增强停、删除、命令、URL 或 Go Agent 改动。新增随机回环端口 Fake Agent 全链路验收，5C-10A-B 与 5B-13A-A 真实设备验收在列车下电期间继续冻结。
- 完成 Web 演进阶段 5B-2A：新增纯 Python `OnlineMrApplicationService`、LOCAL 执行入口和所属局点 `tasks.db` 中的 Task/Session 映射；任务快照显式记录局点/设备摘要，会话通过 `online_mr_session_created` 结构化事件幂等关联，业务阶段与 Job Center 七状态保持分离。
- 统一 Online MR 启动失败与遗留会话状态：会话创建后的初始连接失败固定落为 `FAILED`，显式恢复核对将失去活动宿主的旧会话标为 `ABORTED`，均保留 raw 且不触发解析或打包；Legacy Qt、自动时长、Traffic/Agent、API/Vue 和正常停止/最终化顺序未修改。
- 完成 Web 演进阶段 5B-1：新增 Online MR 会话/日志/指标/Artifact/备注 DTO 与纯 Python 只读 `OnlineMrQueryService`，兼容旧或不完整会话、缺表解析库、日志增长和安全相对引用；Qt Legacy 页面、采集启停、Traffic/Agent、FastAPI/Vue 与 schema 均未修改。
- 固定 Online MR 停止、最终化和打包契约：Traffic、SSH、raw writer 与摘要完成 flush 后才允许最终解析和原子发布 ZIP；强停或文件稳定性未知不得伪装完成，必须保留 raw 并允许后续重新最终化。
- 完成 Web 演进阶段 4D：Qt Web Shell 改为非阻塞等待本地 FastAPI，增加启动/失败重试页、外链系统浏览器跳转、JavaScript 日志和退出前 WebSocket 卸载；关闭后不残留 Uvicorn/Python/QtWebEngine 进程，普通 Qt 入口继续不依赖 FastAPI 或 Node。
- 修复轨旁 AP 业务详情联表数据含嵌套字典时的显示文本提取异常，避免该详情页在归一化展示值时触发 `TypeError`。
- Agent 发布工具统一从 `resources/tools/windows-x64/` 取用 fping/iPerf3，交付包只复制 Agent 所需工具；IPOP 不再作为 Agent 运行依赖。
- 完成 Web 演进阶段 4C：新增 Traffic REST API、按 Run 订阅的 `/ws/traffic/{traffic_run_id}` 和 Vue“网络工具 / 流量测试”页面，支持 iPerf Server、iPerf Client、高频 Ping、实时带宽/RTT 图、日志、历史、停止和原配置重试；高频样本继续不进入全局 `/ws/tasks`。
- 完成 Web 演进阶段 4B-2：新增 `TrafficTestApplicationService`、本地/Agent 执行适配、远端 Supervisor、Controller/Agent Task 映射、持久事件流和 Controller 重启恢复；尚未创建 Traffic REST/WebSocket 或 Vue 页面。
- 新增每局点 `traffic_runs.sqlite`，只保存 Traffic Run 索引、Agent 映射和独立高频 Ping 样本；iPerf interval 继续只写既有 `iperf_results.sqlite`，Agent 事件重放使用远端事件键幂等去重。
- 新增纯 Python `LocalProcessAdapter` 和三个 Traffic Job handler；高频样本不进入全局 Task Event 表。本地 fping `packet_size` 已传入 `-b`，多目标 Ping 批量落库，timeout 不再伪造 RTT=0。
- Agent Token 继续只保存在会话级 Vault；Agent Traffic 启动、轮询和停止留在 Controller 进程内。无 Token 恢复标记 `CREDENTIAL_REQUIRED`，Controller 停止轮询不会停止远端任务。
- 完成 Web 演进阶段 4B-1：Windows Go Agent 新增真实 `fping` 任务、每任务增量事件游标、结果描述和 iPerf 3.20 强类型参数；`ping_probe` 继续明确为 TCP Connect，不伪装为 ICMP Ping。
- Python `AgentHttpClient` 新增 fping/iPerf 启动、任务查询/停止、事件和结果的强类型 DTO/方法；本阶段未创建 Traffic 数据库、应用服务、Controller 轮询、FastAPI Traffic API 或 Vue 页面。
- 完成 Web 演进阶段 3：新增每局点 `agents.db`、Agent 配置/运行快照分离、`AgentControllerService`、会话级凭据、健康检查调度、Agent REST API、`/ws/agents` 与 Vue Agent 管理页面；本阶段不提供任何业务任务启动接口。
- Windows Go Agent 新增向后兼容的 `GET /api/v1/capabilities`；Controller 对旧 Agent 保留未知能力，不根据操作系统猜测。Element Plus 改为按需导入，Dashboard、任务中心与 Agent 页面按路由分包，移除阶段 2 约 1 MB 单包警告。
- 统一既有 Qt 窗口标题为 `NetConsole v1.3.8 by WXJ`，分离 Git SSH 推送地址与关于页 HTTPS 浏览地址；修复弹出模块错误复用“设备管理”的当前页归属。
- 统一轨旁 AP 规划、轨旁 AP 业务和在线解析表格的选择、复制、列宽与上下文菜单；日志中心首次进入异步加载并明确显示加载/空/错误状态，启动期不再记录逐次 geometry 噪声。
- 网络工具移除本地网卡配置入口，工具箱移除“本机路由”；IPOP v4.1 改为用户在系统设置中配置的可选外部工具，所有正式发布包均不携带其二进制；Online MR 移除独立“收起设备列表”按钮并保留自动折叠逻辑。
- 功能开关配置页改为仅源码开发态可见，新增可持久化“工程师打包”选项和 engineer edition；系统设置中未接入运行逻辑的参数统一禁用并标注“未实现”。
- 新增统一结构化文件契约和强导入校验；XLSX/CSV/JSON/ZIP 校验模块、类型、schema、必要结构、字段、非空数据和 ZIP 路径安全，主要导入入口在业务层先完整校验再写入。

### 文档

- 以当前代码、测试和近期提交为基线，全面同步根 README、架构、Job/Export、重构地图、Feature、数据路径、构建、UI 表格和业务专题文档。
- 新增 Online MR 实时采集与 SNMP Center 专题，明确实际状态、命令、并发、缓存、数据目录、查询/导出路径和功能限制。
- 明确 Job Registry 当前注册 86 个任务、分属 11 个 handler 模块但领域迁移未完成，设备批量线程仍未进入 Job Center；AP Identity 继续只读 shadow/diagnostics，阶段 8.3 可见宿主保持 hold。

### 架构
- 完成 Web 演进阶段 2：每局点 `tasks.db` 正式保存任务快照和结构化事件，新增 `TaskRepository`、`TaskEventHub`、恢复核对、任务 REST API 与 `/ws/tasks`；Qt 继续通过兼容 signals 使用原 Job/Worker 协议。
- 新增 Vue 3/TypeScript/Vite/Element Plus/Pinia/Vue Router 基础工程，提供 App Layout、Dashboard 空页和任务中心列表/详情/日志/停止入口；当时的 FastAPI 静态目录与 SPA fallback 已在后续 Electron-only 收敛中替换。
- 新增 Registry 级 `FeatureStatus`；SNMP Center 与无线勘测设为不可由 profile 重开的 `DISABLED`，Qt 导航/页面入口和 Web 路由关闭。网络工具无线扫描单独登记并保持可用，Web 迁移为 HOLD。
- 新增 Web 演进阶段 0/1 基线：保留现有 Python Core，增加 Desktop/Server `RuntimeMode`、Pydantic API DTO、FastAPI 健康检查/OpenAPI 和不替换当前主窗口的 `--web-shell` 实验入口；Vue 与业务 API 尚未开始。
- 将 Job 文件、取消文件、七状态、JSONL 分块解析、终态和清理下沉到无 PySide6 依赖的 `TaskRuntime`/`TaskApplicationService`；原 `BackgroundProcessManager` 保留为 Qt/QProcess Adapter，现有 JobSpec、Registry、handlers、Worker 和 Export Process 不变。
- 本阶段冻结 SNMP Center 与 `module.wifi_survey`，未修改 MR/MESH/AP/光衰/iPerf/SNMP/无线勘测算法、数据库 schema 或 Agent 协议。
- 已建立 NetConsole 分层架构规范。
- 已引入并整理 Job Center 规则，以领域注册表替代巨型任务分发。
- 已明确 UI 线程治理、Worker Process、Export Process 和 Domain Service 边界。
- 已为后续 AC / SNMP / MR / iperf / Export / Agent 开发提供统一规范。
- 已将车载 MR 在线 SSH 实时采集迁入长运行 Job / Worker Process，页面不再执行 SSH、采集循环、大日志解析或停止后打包。
- 已集中在线 MR 命令序列与会话路径，停止时协作取消并清理 SSH/文件句柄，压缩失败保留原始日志；Worker stdout 仅输出 UTF-8 JSONL。
- 在线 MR 手动/实时解析与分析报告分别接入 Job Center 和 Export Process，主程序侧保留可替换执行端边界。
- 新增独立 Windows x64 Go Agent V1：提供 HTTP/Web 目标管理、iPerf server/client、并发 TCP 探测、MR SSH 原始采集、统一任务状态、Token 鉴权和原子 ZIP 打包；Windows 工具统一由 ToolManager 读取 `windows-x64/{iperf3,fping}` 配置路径，并通过 API/Web 展示检测结果，不扫描旧目录。Agent 不主动注册/上传，Python 主程序的多 Agent 管理页面尚未接入。
- SNMP GET、GETNEXT、GETBULK、WALK、SET 查询执行链路已接入 `snmp_query_execute`；Worker 负责创建查询服务、格式化结果和写入兼容缓存，页面不再直连 SNMP Client 或查询 QThread。
- SNMP 查询支持统一进度、异常与协作取消事件；MIB 浏览/搜索、全局 MIB 仓库、H3C 映射、Trap、Poll 和产品参考库保持原状。
- 新增 `snmp_collection_execute` 与 `SnmpCollectionService`，支持多设备、多 OID、5～50 并发、失败重试、部分成功汇总和协作取消；每设备使用独立 SNMP Client。
- SNMP 批量结果以原子 JSON 缓存保存任务摘要和去敏 records，包含 device_id、OID、value、timestamp、success、error，不新增数据库表。
- 新增 `services/ac` facade，FIT-AP/AP状态/Radio/LLDP 资源刷新复用既有 `ac_fit_ap_resources_refresh` 进入 Job Center；H3C CLI collector、parser、raw log 和 repository 规则保持不变。
- AC 页面不再为资源刷新创建 `AcResourceCollectThread`；取消、异常和完成改为统一 Job 终态。SNMP Collection 仅在提供明确 OID 与已验证映射器时使用，避免未经验证的数据覆盖 FIT-AP 主数据。
- 新增 `AcOpticalService`，FIT-AP 全量与单 AP 光衰采集复用 `ac_fit_ap_optical_refresh` 进入 Worker；页面不再创建 `FitApOpticalCollectThread` 或直接调用光衰 collector。
- 光衰迁移保留 H3C CLI 命令、解析、阈值、重试、历史合并及 repository 规则；AP 离线关联与交换机侧光模块状态在 Domain 层完成，不修改 AP 统一模型、轨旁业务或数据库结构。
- 新增 `AcCommandService` 与 `ac_command_action_execute`，AC 页面固化新上线 AP、开启 AP 远程登入等现有命令动作改由 Worker Process 执行，不再创建 `AcCommandActionThread`。
- 命令迁移保留原确认弹窗、H3C command profile、命令白名单、连接/编码、逐命令超时、尾部 read-timeout 特殊成功判定及 raw log；固化 AP 继续执行 `wlan auto-ap persistent all + save force`，远程登入继续执行 `probe + wlan ap-execute all exec-console enable`。
- 完成 AP 统一模型阶段 0 评估，新增 AP 数据来源、标识/字段矩阵、消费者读写边界、不可破坏业务规则、风险清单和阶段 1～6 迁移路线。
- 评估确认现有 `ap_entities` 应作为统一 identity 基础，不新增第二张 AP 主表；本阶段未修改生产模型、数据库 schema、Repository 写入、轨旁/光衰/MR/Mesh 规则、页面或导出字段。
- 完成 AP identity 阶段 1，新增不可变 Identity/Radio/Location/Observation/Candidate/Evidence 模型、严格 MAC/名称/里程规范化、保守 resolver 和六类只读 row adapters。
- 新工具尚未接入任何生产流程，不写数据库、不访问 UI/Worker/网络，也不承担光衰、轨旁或 MR/Mesh 业务判断；Peer 只命中 AP MAC时保持 unresolved 并记录低置信证据。
- 完成 AP identity 阶段 2，新增 AC FIT-AP/扩展信息 shadow adapter 与结构化报告；统计 matched、unresolved、ambiguous、identity_changed、name-only、MAC-like name 和缺失 AC 作用域。
- `fit_ap_extension_preview/commit`、`ac_ap_extensions_refresh/save` 只附加 `identity_shadow`；旧 preview/result 字段、commit/save service、legacy helper、Repository SQL、schema、UI 和导出保持不变。
- 完成 AP identity 阶段 3，新增 AC 光衰只读 identity adapter；区分 AP 侧、交换机侧、合并和离线记录，统计 matched、unresolved、ambiguous、identity_changed、interface-only 和缺失 AC 作用域。
- `ac_fit_ap_optical_refresh` 的 load/collect、all/single 只附加 `identity_shadow`；仅交换机接口、Radio/BSSID 和 Peer MAC 不会被当作 AP identity，shadow 失败不改变原光衰任务结果。
- 原 AP 在线/离线、交换机无光、阈值、H3C 采集/解析、历史合并、Repository SQL、schema、UI 和导出字段保持不变。
- 完成 AP identity 阶段 4 轨旁业务只读接入评估，梳理主页面与兼容 Job、FIT-AP/扩展/LLDP/光衰/离线台账聚合、双击详情、缓存和历史链路。
- 评估确认轨旁行必须同时保留 AP identity 与交换机 UUID+接口 topology identity；当前 serial/MAC/name 和全量详情 fallback 缺少显式 AC 作用域，阶段 4.1 只能旁路记录差异。
- 本阶段未修改轨旁生产代码、lookup、缓存、双击定位、页面/导出字段、Repository SQL、数据库 schema、光衰规则或 MR/Mesh 规则。
- 完成 AP identity 阶段 4.1，新增纯 Python 轨旁 identity shadow service；统计 matched、unresolved、ambiguous、identity_changed、name-only、缺失 AC 作用域、interface-only、LLDP-only 和 optical fallback。
- 轨旁主 snapshot 与兼容 Job 仅在旧 rows 后附加 `identity_shadow`；详情 resolver 仅在旧 matches 后附加 `detail_identity_shadow`，shadow 失败不改变 finished 和原结果。
- 双击详情、候选端口、当前/历史 LLDP、光衰接口 fallback、采集范围、行排序/分页、缓存、导出、Repository SQL和数据库 schema保持不变。
- 完成 AP identity阶段5 MR/Mesh resolver shadow评估，梳理离线MESH、Online MR、Vehicle MR的数据来源、Peer/AP/Radio字段语义、lookup差异、主备链依赖与阶段5.1接入点。
- 评估确认离线/Online仅部分复用`MeshPeerMappingService`，Online页面和Vehicle MR仍有独立缓存/旧lookup；Peer MAC、Peer Radio、BSSID和AP MAC不得折叠。
- 记录Online MR报告重复MAC列、离线section持久化不完整、无作用域名称和Vehicle lookup副作用等现有风险；本阶段未修改生产代码、parser、mapping/cache、schema、业务规则、页面或导出。
- 完成AP identity阶段5.1，新增纯Python `MrMeshIdentityShadowService`；统一统计matched/unresolved/ambiguous、identity变化、Peer/AP/Radio重复MAC、Radio/BSSID-only、name-only和缺失AC作用域。
- `mesh_log_import`、`online_mr_parse`、`vehicle_mr_mapping_load`仅在旧result后附加`identity_shadow`；诊断异常返回`available=false`，原任务仍保持finished。
- Candidate只读来自FIT-AP、`ap_entities`和AP扩展；离线只读旧mapping/cache，Online MR只读parsed DB，Vehicle mapping不调用带站点回填副作用的旧lookup。parser、DB写入、主备链、短链、乒乓、RSSI、UI和导出字段保持不变。
- 完成AP identity阶段6导出字段去重诊断评估，盘点MR/Mesh、Online/Vehicle MR、轨旁AP、AC光衰、FIT-AP、OmniPeek和无线扫描导出入口、字段语义与现有契约测试。
- 评估区分Online MR当前页面Export Process报告与兼容直接详细报告；后者存在PeerMac、AP MAC、Peer Radio MAC三列同源风险，本阶段仅记录，不修改SQL、表头或行值。
- 阶段6只设计阶段6.1只读diagnostics；未修改任何生产Python、数据库schema、Repository SQL、parser、workbook/CSV/NAM、样式、列宽、WPS/Excel兼容、页面或业务统计。
- 完成AP identity阶段6.1 P0，新增纯Python `ExportIdentityDiagnostics`；Mesh链路明细以流式旁路计数并在Export Process finished result附加元数据，Online MR兼容详细报告在旧rows后附加`result_metadata`。
- diagnostics覆盖Peer/AP/Peer Radio重复、MAC-like名称、Radio/BSSID-only、缺失MAC/min RSSI/备链和字段存在性；异常降级为`available=false`。原workbook、Sheet、表头、SQL、三列同源值、样式、列宽、筛选、冻结、parser和业务规则未改，默认不生成sidecar。
- 完成AP identity阶段7真实局点只读观测方案，覆盖AC扩展、光衰、轨旁、MR/Mesh、Mesh导出和Online MR兼容报告六类结果，定义运行步骤、统一指标、采样范围、风险分级、回滚和阶段8决策门。
- 阶段7规定MAC/IP/名称/路径使用campaign HMAC或token，完整result/items/evidence/raw log/SQLite/xlsx不得提交；阈值只作评估门槛。本阶段未新增脚本、sidecar、UI或生产业务改动。
- 完成AP identity阶段8只读展示方案评估，核对六类shadow/diagnostics真实结构，定义安全聚合允许列表、禁止字段、UI/报告候选、默认关闭、全局kill switch、不可用状态和权限边界。
- 阶段8确认当前没有独立Job Center任务详情或通用诊断中心；阶段8.1必须等待真实局点观测准入并只选一个维护宿主。本阶段未实现UI、feature flag、报告、数据库、sidecar或生产逻辑。
- 完成AP identity阶段8.1最小实现，新增默认关闭的纯Python `DiagnosticsSummaryViewModel`；只读取三类既有result metadata的允许列表聚合，过滤明细、身份、路径和未知字段，并将异常安全降级。
- 当前没有统一Job详情宿主，因此未新增Qt组件、页面入口或持久化；风险等级只提供只读建议，不改变Job/Export终态、resolver、数据库、导出文件或业务规则。
- 完成AP identity阶段8.2 Job详情宿主接入评审，梳理普通Job、Export、Online MR长任务、AC资源/光衰、轨旁和MR/Mesh七类终态result流转，并比较六类候选宿主。
- 评审确认当前没有任务详情/历史/统一结果面板或诊断中心；未来首选只接收ViewModel的显式非模态任务详情弹窗，但统一启动点批准前阶段8.3保持hold。本阶段未修改生产Python、Qt UI、feature flag、数据库、导出或业务结果。

### 测试
- 新增 Go Agent 的目标脱敏/原子写入、Token 鉴权、工具路径/DLL/结构化错误、任务互斥/停止/打包、Windows 子进程工作目录与输出、TCP 探测、假 SSH 多 Shell 采集和 ZIP 原子替换测试；Windows 本机已完成 iPerf TCP/UDP 与持续任务停止冒烟。
- 新增可按测试模块启用的 Qt 页面生命周期 fixture，修复 Vehicle MR 测试全部通过后在 pytest 最终 GC 阶段触发 `0xc0000374` 的问题。
- Qt fixture 保持单一 `QApplication` 强引用并逐条清理顶层窗口；带异步任务的页面不做全局强制清理，避免中断仍在运行的 QProcess。
- 新增 SNMP 请求模型兼容、五类操作 handler、Worker JSONL 成功/异常/取消、结果缓存和页面提交/状态恢复测试。
- 新增 100 设备并发、部分 timeout、重试、停止策略、取消、JSONL、去敏缓存和内部提交接口测试；增加默认跳过的真实设备 GET/WALK/GETBULK smoke 框架。
- 新增 AC Domain 的 CLI/SNMP 策略、未映射拒绝、Job finished/failed/cancelled、页面 Job 提交和依赖边界测试；AC 既有业务回归保持通过。
- 新增 AC 光衰批量/单 AP、离线关联、交换机无光不误判、采集失败、部分成功、取消单终态、UI 提交与状态恢复测试。
- 新增 AC 命令顺序、安全白名单、结构化错误、Job 成功/失败/取消、Worker JSONL 防污染、确认弹窗和 UI 终态恢复测试。
- 新增 36 个 AP identity characterization tests，覆盖 MAC/名称/UUID/APID 作用域、跨 AC 歧义、显式 Radio/BSSID、Peer observation、位置辅助证据、PIS/信号网络域和只读依赖边界。
- 新增 15 个 AC identity adapter/Job 兼容测试，覆盖 old/new 一致、unresolved、ambiguous、候选变化、作用域、Radio/BSSID 保护、shadow 失败不阻断及旧写入路径保留。
- 新增 AC 光衰 identity shadow 测试，覆盖 AP/交换机/离线记录、跨 AC 歧义、name-only、H3C MAC、Radio/BSSID/Peer 边界、Job load/collect/single 兼容、失败隔离和回滚路径。
- 新增轨旁 identity shadow 测试，覆盖 UUID/MAC/name、跨 AC 歧义、interface/location/LLDP/Radio/BSSID保护、主 snapshot/兼容 Job、详情 fallback、失败隔离和输入不变。
- 新增MR/Mesh identity shadow测试，覆盖Peer MAC低置信边界、显式Radio/BSSID、duplicate MAC诊断、old/new变化、section-only、Vehicle name-only、三个Job兼容和失败隔离。
- 新增Diagnostics Summary ViewModel测试，覆盖默认关闭、三类来源、export别名、白名单过滤、samples禁用、安全状态、风险建议和异常不影响业务结果。

## v1.3.7 - 2026-07-08

### 新增
- 新增磁盘清理入口，用于扫描和清理软件运行日志、缓存和临时文件。
- 新增开源许可说明入口，展示第三方组件、版本、许可证和用途。

### 优化
- 优化启动流程，主窗口优先显示，日志清理和缓存清理延后到后台执行。
- 优化 MR 原始 MESH 日志分析大数据页签加载体验，减少 UI 卡顿。
- 优化车载 MR 离线收集分析 Excel 报告，默认输出诊断型汇总、问题、切换、MESH 质量和证据类 Sheet，不再默认导出大体量明细和趋势图。
- 优化 MR 原始 MESH 链路明细导出字段，移除“归属来源”和“Peer Radio MAC”，保留现场排查需要的 Peer MAC、对端射频口、归属信息和源定位字段。
- 优化文件管理设备侧操作为只读下载模式。

### 修复
- 修复车载 MR 收集分析图表 tooltip 残留和遮挡问题。
- 修复功能开关默认注册和空值回退导致的模块页丢失问题。
- 修复 MR 原始 MESH 主链路建链顺序和 Active 主链路区段 RSSI 统计不一致问题，确保平均、最低、最高和 P10 RSSI 来自同一组有效样本，缺失数据统一显示为 N/A。
- 修复 MR 原始 MESH 导出中“平均 RSSI/最高 RSSI 有值但最低 RSSI 为空”的问题，单样本区段保持平均、最低、最高一致。

## v1.3.6 - 2026-07-06

### 优化
- 优化车载 MR 在线收集、Mesh 日志分析和轨道交通相关页面体验。
- 增强日志中心分页、中文化和运行日志清理能力。
- 优化无线扫描页面的基础交互和导出体验。

### 修复
- 修复部分设备采集和解析结果显示不一致问题。

## v1.0.0 - 2026-06-12

### 新增
- 初始版本包含设备管理、无线扫描、车载MR在线收集和基础日志查看能力。
