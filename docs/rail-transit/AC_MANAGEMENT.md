# AC 管理

普通 AC device 详情的“编辑 AC 名称”复用库存写入逻辑及正式 PUT 设备接口，仅修改名称，保留类型、组织与地址；提交前重新核验运行权限，携带原元数据快照并独立读回后刷新目录与详情。写入失败或读回不一致不显示成功。独立 FIT v4 目录仍只读，此入口不修改 FIT 实体或归属；Electron 与真实设备尚待验收。

V2 独立 FIT-AP 目录提供只读子资源 `GET /api/v2/integer/catalog/acs/{ac_id}/fit-aps/{fit_ap_id}/management-addresses`。请求必须带当前 `site_id`、`requested_launch_id` 和桌面会话认证；响应按 PRIMARY、BACKUP 返回独立地址 ID、角色及规范地址，支持退役 AP 的资料查询。地址只来自独立 FIT-AP 表，不回退同号普通设备；空地址集合与缺失地址能力分别返回空列表和不可用。该接口不授予采集或写入权限，现有目录详情响应不变；Renderer 地址展示尚未接入。

独立 v4 Catalog 提供只读 `GET /api/v2/integer/catalog/acs/{ac_id}/fit-aps/{fit_ap_id}/collection-subjects/{domain}`，domain 仅为 `tasks` 或 `history`；必须传精确 site/launch、task_id、session_id、observation_kind，可按 observation ordinal 分页（最多100项）。读取已登记的 FIT_AP subject 及 History receipt 摘要，不读取 Raw 内容、不推断当前归属：AP 改派后仍按 subject 保存的原 AC 查询。缺能力、DDL变化或父任务/会话/receipt 绑定损坏返回不可用，不伪装空成功。本入口尚未接 Renderer、生产 subject writer、事实回放或导出，也不代表四库采集闭环已完成。

V2 原生 AC/FIT-AP 资源采集在同一个受控连接中尝试读取 `display wlan ap all radio verbose filter bbssid`。已获准的切换记录先采集，连接记录的 FIT-AP 整数身份附件优先占用 Raw 容量。BBSSID 读取超时或完整回显超出剩余 Raw 容量时，该次 Raw 省略此命令。回显已落盘但增强后的 Facts 超出容量时，保留完整 Raw，Current 和 History 省略整批 BBSSID 结构化证据。缺少 BBSSID 证据表示该次无法核证相应观测。

快照中的 `bbssid_observations` 按 AP 与 Radio 保留当次报告值。同一 Radio 有多个值或同一值出现在多个 Radio 时标为冲突。没有唯一 AC 原生 APID 时无法核证归属。BBSSID 证据仅适用于该次快照，车辆位置回放仍需要带有效期的 FIT-AP 整数身份及事件字段类型证据。
BBSSID 表仅解析 RID `1`、`2`、`3`。其他 RID 行保留在已封存的命令原文中，同批合法 Radio 观测和核心资源仍可查询。

轨旁端口 PVID 候选发现只使用当前逐站规划的 VLAN 集合；最终核验在 AP 身份解析后，将实际端口 PVID 与该 AP 归属站点的规划 VLAN 比较，不通过交换机所属站点或 VLAN 反推 AP 身份。相同 VLAN 跨站点是合法情况。旧 VLAN 分组数据不参与当前候选或核验。规划和核验细节见 [轨旁 AP 逐站规划](./base-data/TRACKSIDE_AP_PLANNING.md)。

FIT-AP 更换所属 AC 后，单台设备详情只显示与本次归属代次相符的本机观测。采集前后均须核对整数身份和经确认的序列号。证据不足时详情显示未知。AC 资源列表、导出和历史仍可查看原采集回显。

V2 设备档案的“AC 归属历史”按 FIT-AP 整数 ID 显示首次登记和改派时刻、前后 AC 及归属代次。首次记录发生在旧站的改派操作时，旧 AC 只作为改派前归属显示，其起始时刻未知。当前归属与改派记录在同一个 Static 事务写入，既有采集按原代次回放。完整 Static 快照可保留这段归属历史。

轨旁 AP 的最近采集状态也核对已换属设备的整数 ID 和归属代次。只有 AC 原始采集中的唯一序列号证据匹配当前归属，在线或离线才计入汇总。证据不足时计为未知。

## 当前状态

Electron AC/FIT-AP 处于 `PARTIAL / IMPLEMENTED_UNVERIFIED`。`/ac-management/fit-aps` 已不再是数据库只读页：Feature `capability.ac.refresh` 的“更新 AC 信息”“更新 FIT-AP 资源”、AP 详情“更新当前 AP 详细信息”和“获取 AP 详细信息”都会创建持久化后台任务，经共享 Python Application Service 连接所选 H3C AC、保存 raw/命令记录并更新当前局点数据库。页面也已接入两项受控 AC 写动作、FIT-AP 资源 XLSX、当前 AC 范围的 OmniPeek 名称表导出和桌面版单 AP 外部终端；受控真实 AC/FIT-AP 采集已完成小范围现场验证，但 Electron 人工验收和全量现场验收仍待完成，全部缺口完成前不得标记 `COMPLETE`。

`capability.ac.dangerous_actions` 与 `capability.ac.external_terminal` 已从开发隐藏项转为正式客户版默认功能。Feature Profile schema 2 直接定义 Customer/Full 的交付状态；本次按 Clean Install 验收，不迁移 schema 1 配置或 Renderer AppData。

以列车为中心的 Mesh-Link 在线监控已并入 `/rail-transit/train-online`，AC 管理不再提供独立页面、导航或页面 Feature。底层 API 与 `module.train_online` 共用门禁，Parser、Query Service、历史快照和 `ac_mesh_link_refresh` Task 继续作为列车在线状态的事实源。完整领域与匹配规则见 [轨道交通无线业务模型](./WIRELESS.md)。

当前 FIT-AP 更新链路为：

```text
Vue AC 管理 -> POST /api/ac-management/refresh/fit-ap
  -> AcWebApplicationService -> ac_fit_ap_resources_refresh Job
  -> AcResourceService -> H3C CLI collector/parser -> AcRepository
  -> 当前局点 devices.db + raw/commands JSONL
  -> Worker 终态返回有界持久化摘要 + reload_required
  -> Vue 通过分页 GET 重新读取 SQLite + 全局任务中心展示任务详情
```

查询仍通过 SQLite URI `mode=ro` 和 `PRAGMA query_only=ON`；写入只发生在后台采集 Worker 的 `AcRepository`。数据库升级仅对 `ac_fit_ap_resources` 与 Radio history 执行幂等加列，不删除、不重建主库。

`ac_info_refresh`、`ac_fit_ap_detail_refresh` 和 `ac_fit_ap_resources_refresh`
的 collect 终态均不携带完整 FIT-AP 资源、LLDP、BSSID 或 raw，只返回
更新计数、collect run、失败命令摘要、snapshot revision、
`data_persisted`、`reload_required` 及页面所需的小型 collection 摘要。
`ac_fit_ap_resources_refresh(mode=load)` 也只返回 AC、summary、资源数量
和 `loaded`。这使任务回执与资源查询彻底分离，避免大局点结果超过 Worker
1 MiB 单帧限制；活动页面使用正式分页接口读取资源。

`ac_fit_ap_optical_refresh` 的 collect 终态同样只返回成功/失败数量、
collect run、并发与重试轮次、持久化状态和 AP Identity 聚合，不返回完整
FIT-AP 资源、光衰行或逐项 Identity 明细。`mode=load` 只返回 AC、summary、
资源/光衰行数量、有界 Identity 聚合和 `loaded`。页面在任务完成后重新查询
SQLite。单 AP 日志耗时从线程实际执行时计算，不再包含等待线程池槽位的
时间；Windows 并发上限保持 64，AP 控制台启用、三条 Telnet 采集命令和
超时不变。

## FIT-AP Current 权威与作用域

AC 采集得到的 Current 按 `ac_device_uuid` 隔离，正式权威表为：

- `ac_fit_ap_resources`：AC 资源 Current；
- `ac_fit_ap_details`、`ac_fit_ap_radio_details`：AC 详情和 Radio 详情 Current；
- `fit_ap_lldp_current`：AC 侧 FIT-AP LLDP Current；
- `ac_fit_ap_optical`：AC 侧 FIT-AP 光衰 Current。

`AcRepository.list_fit_ap_optical()` 和
`AcRepository.list_all_fit_ap_optical()` 只读取 `ac_fit_ap_optical`，并按
`(ac_device_uuid, AP Identity)` 保留各 AC 的观测。`optical_current` 与
`fit_ap_radio_current` 是按当前 Site、物理 AP 聚合的有界投影，分别通过
`list_optical_current()` 等明确的 Site 物理查询入口读取；表名中的
`current` 不代表它们可以替代 AC Current 权威。

`fit_ap_snapshot_status` 是采集终态契约，允许值为
`NOT_COLLECTED`、`SUCCESS_WITH_ROWS`、`SUCCESS_EMPTY`、`FAILED`。状态同时
出现在终态回执顶层和 `collection` 兼容摘要中，且两处必须一致。它描述的是本次
FIT-AP Resource snapshot 是否完整可提交，而不是解析器是否碰巧得到行；必需命令
失败、快照不完整或无法判定时即使存在部分 rows 也必须为 `FAILED`，并保留上一次
成功 Current。只有确认完整成功且确实无 AP 时才使用 `SUCCESS_EMPTY` 并替换为空。

轨旁 AP 的 Site 级更新在没有车站/AP 定向条件时，枚举当前局点全部纳入范围的
H3C AC 角色（设备类型 `AC` 或 `wireless_controller`），逐台独立刷新并汇总
结果；单 AC 定向刷新仍是局部补采，不等同于 Site 全量更新。多 AC 结果允许
`PARTIAL_SUCCESS`，一个 AC 失败不得回滚或清空其他 AC 的 Current，也不引入
HA/Master/Backup 推断。

AC 总览、轨旁 AP 业务和 AP 扩展的本地重建终态也只保留行数、总览统计和
有界 AP Identity 聚合；完整总览、离线台账、业务行和扩展行由现有查询接口
读取。终态完成不再等价于把页面明细复制进任务结果。

## 页面能力

无线管理以 `/ac-management` 为统一工作台。控制器和 AP 分组在左侧选择，FIT-AP 查询与配置对比在中间工作区。原 `/ac-management/fit-aps` 深链重定向并保留筛选和 AP 参数。控制器部署关系沿用原有受权限控制的界面。

普通 FIT-AP 更新在现有 AC 会话内可选执行 `display wlan ap-group`。原始回显沿用 AC 采集日志，局点下的 `trackside_ap/parsed/ap-groups-*.json` 按控制器存放可重建投影。最近尝试状态和最近成功快照分别更新。失败或无法获取时继续显示上一次成功数据。空分组只由明确的零分组回显产生，`N/A` 保持成员未知。

分组筛选先限定 AC，再匹配实际成员中的规范化 MAC 或唯一 AP 名称，然后分页。标注 `(AP name)` 的标识按名称处理。分组规则不参与匹配。型号分支仅展示 AC 返回的型号，页面筛选与筛选导出复用同一逻辑。

- AC 总览：管理 IP、型号、软件版本、AP 总数、在线/离线/未认证、Radio 数量、关联光衰异常和数据更新时间；
- FIT-AP：后端搜索、筛选、排序和分页，默认按连接交换机自然升序、其次按归一化端口自然升序，缺失项后置；前端通过统一 `NcDataTable` 保存列显隐、顺序、手工列宽和固定位置，物理接口统一显示 `GE/XGE/25GE/40GE/100GE` 简称；FIT-AP、配置、Radio、历史、Mesh-Link、AP 扩展和规划页面不再各自维护列宽算法；
- FIT-AP 资源导出：Feature `capability.ac.fit_ap.resource_export` 提供“当前筛选结果 / 已选择 AP / 当前 AC 全部 AP”三种范围，筛选复用页面 Query Service 且不携带分页。用户点击后先选择最终 `.xlsx` 路径，取消不创建任务；确认后 Export Process 从当前局点只读 SQLite 重新查询。展示投影按同一 AC 下的规范化 MAC 或序列号合并重复记录；仅有空身份的弱记录在同名且只有一个强身份候选时并入强记录，同名但 MAC/序列号不同或同名均无身份的记录保持独立，不删除数据库历史。这样“AP资源清单”一台 AP 一行，“Radio明细”一条 Radio 一行，并附“导出说明”。主表删除无实际数据的“项目名称”“线路名称”，在“AP型号”后增加“AP序列号”；序列号只读取已持久化的 `ac_fit_ap_resources.serial_number` 或未认证 AP 资源的同名字段，不新增采集命令、不连接现场设备。AP 主表最终按连接交换机、规范化连接端口自然升序，缺失交换机/端口后置；缺失的光衰、LLDP、站点、区间、MAC、序列号或 Radio 保持空白并写入“数据完整性”，单台缺失不阻断整份文件。该字段契约使用 FIT-AP 资源 XLSX schema v2；Radio 时间、Radio MAC、AP 序列号、连接端口和 AC 软件版本使用具体列宽规则，长备注/说明列启用换行。Artifact 就绪后直接写入预选位置，不再突然弹出第二个保存窗口；失败时保留 Artifact 并允许在任务中心重新选择位置。该导出用于资产核对，不替代设备管理清单或 OmniPeek `.nam` 名称表，也不会在导出时连接 AC、AP 或交换机；
- AP 详情：基本信息、connection-record、Radio 1/2 状态/模式/频段/信道/带宽/利用率/功率/客户端/BSSID、LLDP/端口、交换机光模块和 AP 侧光衰；
- 真实更新：AC CPU/内存/型号/版本/HTTPS 端口、FIT-AP 普通资源、批量 Radio BBSSID、所选 AP 深度 BSSID、FIT-AP 详细信息和 FIT-AP 光衰；FIT-AP 光衰默认共享并发 64，运行时按平台上限和目标 AP 数裁剪，并通过 `tasks.db` resource key 阻止同一 AC 与轨旁更新重复执行；任务进度、取消、失败、部分命令失败、页面重启恢复和完成后结果刷新；业务页只保留紧凑摘要，停止、日志和 Artifact 统一在 Electron 任务窗口处理；
- 单 AP 定向更新接受 H3C 常见 `xxxx-xxxx-xxxx` MAC，后端统一规范化为标准格式；前端提交时优先使用 `ap_uuid`，其次 `ap_mac`，最后 `ap_name`，避免展示格式差异误拦稳定目标。
- 真实 AC 写操作：只保留历史产品契约中的“固化新 AP”和“开启 AP 远程登录”两项固定命令；Feature `capability.ac.dangerous_actions` 是正式客户版默认功能，仍必须经过命令预览、摘要校验、二次确认、真实后台 Task、取消和持久化审计；不在 AC 页扩展单独 `save force`；
- OmniPeek 名称表：Feature `ac.omnipeek_name_table_export` 是正式客户版默认功能。窗口提供线路名、输出目录、三类数据源及真实数量、轨旁/车载导出内容、Radio 模式、颜色、结构化逐行预览、状态筛选、搜索、分页、选择和受控强制导出；AP 扩展信息只匹配当前 AC 的 FIT-AP，车载 MR 由用户决定是否加入。预览和 `.nam` 导出分别进入 Job Center 与 Export Process，继续复用共享 MAC 推导、冲突校验、导出日志、Artifact 清单、取消和恢复规则；
- 单 AP 外部终端：FIT-AP 行菜单由 `NcDataTable` 的类型安全菜单模型统一渲染，保留详情、光衰更新和复制动作。Feature `capability.ac.external_terminal` 与 `desktop.native_bridge` 均为正式 Electron 默认功能；Python 只接受 AC/AP/终端类型语义 ID。H3C FIT-AP 外部终端使用固定 Telnet 23 端口直接打开，不保存、不读取、不传递 FIT-AP 用户名和密码，也不依赖设备管理中同 IP 设备或 SSH 配置。AC 管理与轨旁 AP 业务共用 `useExternalTerminalLauncher.ts` 的 options、终端选择、launch、提示和防重复逻辑；轨旁 AP 只提交精确关联的 AC/AP ID。工具集中的外部终端配置仍由 `available_external_terminal_configs` 管理，再通过 `DesktopActionService` 启动。Browser/Server、离线和无 IP 场景拒绝，API 不接收或返回程序路径、参数、协议、端口、用户名和密码；
- 配置快照：历史列表、受控正文分块、行号、搜索和同批次 running/saved 差异；
- 刷新：总览和详情 15 秒，FIT-AP 与快照历史 30 秒；页面隐藏或卸载后停止，连续失败三次后降为 60 秒并保留最后一次成功数据。
- Mesh-Link 底层能力：AC 管理只保留受控采集、Parser、结构化快照、raw 和基础设施查询，不再呈现列车监控页面。列车、CT/TC 端点、当前 AP、RSSI、位置、匹配状态和两侧收光统一由“轨道交通 / 列车在线情况”展示。

Radio State/Usage/Clients 来自真实 `display wlan ap all radio` fixture；Mode/Band 只从 H3C `display wlan ap all radio type` 原文提取，缺失时显示“--”，不按 RID 或信道推断。connection-record 与 radio type 已用 H3C 官方样例做契约测试，仍需真实 AC 验收。普通批量更新在固定命令序列中执行 `display wlan ap all radio verbose filter bbssid`，该命令使用独立 120 秒读取超时并属于可选增强证据：成功时合并 Radio BBSSID，空结果或失败时记录 `bbssid_collect_status/bbssid_error` 并保留原始命令回显，不得丢弃已经由必需命令采集到的 FIT-AP 资源。已有 BSSID 会被保留。单 AP 深度更新使用同一受控命令并只 upsert 所选 AP，不删除同 AC 的其他 AP，也不猜测尚无事实源的 name 作用域 verbose 命令。Web DTO 不返回 AP/设备序列号，不显示 Radio 3。

## V2 FIT-AP 点位资料

AC 管理的已登记 FIT-AP 详情可维护里程、点位说明、当前线路方向与车站覆盖。线路方向可以设为上行、下行或未设置，由当前 AP 单独保存。选择当前局点中有效的正式车站，保存时校验启动实例、AP 与 AC 归属及点位版本。清除覆盖后显示仍有效的直属车站，没有符合条件的直属车站时留空。覆盖只用于当前点位；正式区间、设备组织和历史观测使用各自的登记资料。

首次保存覆盖前备份 Static。完整快照 schema 19 含车站覆盖字段，导入确认显示覆盖数量。首次保存线路方向前备份 Static，完整快照 schema 20 同时保存车站覆盖与线路方向。恢复 schema 17 至 19 的快照后，点位线路方向初始为未设置。

## AP 详细采集、LLDP 与站点边界

V2 connection-record 冷读按原证据验证局点、AC、地址和采集任务。同一采集批次的 AP 名称、APID、物理 MAC 和报告序列号均可唯一核对，且该序列号在采集前后的局点 Static 档案中都唯一对应采集 AC 下的在役 FIT-AP 时，接口附带采集时的整数 FIT-AP ID。历史证据缺少确认档案或存在冲突时，保留设备记录并省略 FIT-AP ID。设备显示的月日时分秒继续按原文展示。

设备档案的 AC 归属历史可直接查看各归属期的接入记录。查询涵盖该 AC 当时已登记的管理地址。AC 换址或 FIT-AP 改派后，记录继续显示采集时的 AC 整数 ID、地址 ID、地址、角色和原始采集时间。已见证改派但缺少上一个归属期起点时，只使用改派前可核证的原始记录。

时间轴可使用 `GET /api/v2/integer/catalog/ac-fit-ap-resources/assignment-connection-history`，提供局点与启动标识、AC 和 FIT-AP 整数 ID、归属期以及最多 31 天的采集时间窗。按 `observed_at_ns` 和 `task_id` 翻页，游标基于扫描快照，本页没有已核实记录时也应读取后续游标。响应中的 `observed_at_ns` 是主机提交的已核实观测时间，上界 `before_ns` 不包含。每条记录带原任务、会话、来源、代次、Raw 摘要及回执摘要，可按原任务和会话读取完整 Raw。只有地址或 MAC 的记录无法证明该 FIT-AP 归属，缺少精确原始身份或出现多个匹配时不纳入该归属期。

`record.device_time` 保留设备原文。接入或离线状态变化的时间范围来自历史事件中同端点、同身份和归属期的前后两次已核实观测（`previous_observed_at_ns`、`observed_at_ns`）。具体发生时点在缺少设备时钟证据时保持未知。单次连接记录中的状态不据以补齐未观测时间段。

FIT-AP 上下线历史保留前后两次采集时间、任务和 Raw 回执。两次 Raw 均证实相同 FIT-AP ID 及 AC 归属期时，事件显示原整数 ID 和已记录的归属期。AC 换址或 AP 改派后，仍可从原 AC 的地址历史按原管理地址回放。回放同时核对任务、会话、采集时间、Raw 回执、APID 以及事件中已核实的档案身份和归属期。早期事件缺少档案身份时仍可查看其原始证据。

- AP 详细信息使用固定 `display wlan ap name <AP 名称> verbose` 命令，支持当前 AC 全量或页面选中 AP；只写入 `ac_fit_ap_details`、Radio 详细表和相应 raw/命令记录，不覆盖其他 FIT-AP 资源。目标 AP 必须属于当前 AC，名称只由后端从已持久化资源生成，Renderer 不提交任意命令文本。
- FIT-AP 直连 LLDP 支持两种动态表头：`Local Interface / Chassis ID / Port ID / System Name` 和 `System Name / Local Interface / Chassis ID / Port ID`。解析先按表头字段位置切片，位置错位时再按 MAC、接口语义回退；缺少合法邻居 MAC 或邻居端口时不生成精确关系。通用邻居名 `H3C`、`Comware`、`Switch` 等只作为原始展示证据，不参与设备匹配；匹配优先级为邻居 MAC 精确匹配，其次反向设备 LLDP，名称/IP 不作为唯一设备证据，多候选返回 `ambiguous`。
- AC 批量 LLDP 的邻居名称与直连 LLDP 分开保存。即使 AC 回显使用通用 `H3C`，只要 MAC/端口可验证，仍保留 LLDP 观测；无法把 MAC 解析到当前局点唯一交换机时显示 `partial/unresolved`，不得按 `H3C` 绑定错误设备。
- 自动关联与手工元数据互不写穿。基础资料 AP MAC 匹配、LLDP 交换机站点和 AC 原始站点分别作为只读证据；当前有效站点只有用户保存的 `station_id` 手工覆盖才进入正式元数据。页面“采用自动关联结果”只是把建议带入编辑表单，必须点击“保存手工覆盖”后才写库；清除覆盖不会删除自动证据。
- 已知错误 LLDP 派生投影由 `AcRepository.repair_invalid_fit_ap_association_projection()` 维护，默认 dry-run；只有显式 `apply=True` 才清除当前光衰/资源表的错误派生字段。该操作不删除 `ac_fit_ap_optical_history`、`ac_fit_ap_lldp_history`、采集 raw 或命令记录，下一次光衰采集可重新生成投影。

Electron 的“打开 AC Web”使用固定 HTTPS URL 规则：优先使用已采集端口，缺失或无效时回退 443；Python DTO 生成受控 URL，Vue 只通过现有 Electron 外部 URL Bridge 打开。

V2 的“打开 AC Web”位于无线管理的 AC 详情。产品功能配置允许时，页面仅为当前选择的已登记主管理或备用地址提供入口。V2 目录尚无 Web 端口字段，因此固定使用 HTTPS 443。点击后重新核对当前局点、会话、控制器和地址，再通过已有桌面桥接打开系统浏览器。未授权、已退役或无法确认的地址不提供入口。此操作不采集设备数据，不改写目录记录。

FIT-AP 详情已提供站点、里程、点位说明和方向保存入口；保存通过受控后台任务写入现有元数据表。归属站点缺失时，Query Service 只在 LLDP 已匹配/部分匹配且邻居唯一对应有站点的交换机时返回建议；页面明确标记“保存后才写入”，不自动修改元数据。Radio、LLDP、光衰历史按 AP UUID 分页读取，仅返回展示白名单字段，不向 Web 暴露 `raw_log_path`，并继续遵守 Web 既有序列号脱敏边界。受控现场采集已覆盖一台 WA6522、一台 WA6624X 和同一 H3C AC 的 974 台 FIT-AP 资源刷新；该证据不替代 Electron 全量人工验收。

## V2 AP 主备切换报表

V2 在 H3C WX3820X 的 Comware 9 R1210P01 管理端点采集 AP 主备切换报表。先用该端点同一来源、generation 和主备角色的已封存设备诊断核对型号及软件版本，再在 AC/FIT-AP 原有命令序列末尾尝试可选的 `display wlan ap statistics switch-over-record`。命令回显随本次 AC 任务的 Raw 保存。超时、拒绝或无法读取报表时，AC/FIT-AP 仍按其必需证据结算。[H3C WX3800X R1210P01 命令参考](https://www.h3c.com/en/d_202403/2062532_294551_0.htm)

任务中心历史可查看设备报出的切换时间、原因、结果、隧道断开原因和原始回显。AP MAC 由同一次 Raw 中可唯一核实的 AP 名称、APID 和 MAC 关联得出。设备时间保留原格式，管理端点列只表示报告来源。完整回显通过原有 Raw 保存操作获取。

## FIT-AP 离线身份连续性

V2 FIT-AP 详情可按登记的主用或备用管理地址查看光衰历史，已退役的 AP 或 AC 也可读取。AP 更换所属 AC 后，本机历史继续按原 AP 和管理地址标识查询，采集时 AC ID 以该次 Raw 收据为准。

无线管理、设备管理和轨旁 AP 详情中的普通光衰单采以页面所选的 AP、AC、归属期、管理地址及主备角色为准。后端在接单和派发前核对当前档案。归属或地址已变更时，请刷新详情后重新选择，原有有效光衰记录仍可查询。

V2 普通 FIT-AP 单次和批量光衰采集支持局点 SSH 中继。退出 NetConsole V2 后，用同一 Windows 操作员账号在本机打开控制台，从安装目录运行以下命令。先为各个需要采集的 FIT-AP 管理地址批准已核实的 SSH 主机指纹，再启用该局点的跳板。

```powershell
$siteId = Read-Host '局点 ID'
.\resources\backend\NetConsoleBackend.exe --v2-site-ssh-relay-prepare --approve-target $siteId
.\resources\backend\NetConsoleBackend.exe --v2-site-ssh-relay-prepare --enable $siteId
```

配置绑定已登记局点、FIT-AP 管理地址和 SSH 端口。跳板与 FIT-AP 分别验证已批准的 SHA-256 主机指纹，然后各自发送登录凭据。启用后，缺少目标指纹、指纹不匹配或中继失败均会终止本次采集。跳板口令由当前 Windows 用户的 DPAPI 保护。轮换已保存的密钥或凭据时，在确认提示输入 `REPLACE`。

需要恢复直连时，运行 `.\resources\backend\NetConsoleBackend.exe --v2-site-ssh-relay-prepare --disable $siteId` 并确认当前局点。

FIT-AP 刷新将 `ap_uuid`、合法完整的 `ap_mac`、`serial_number`、`ap_name` 和 `model` 视为稳定身份字段。本次采集明确返回的有效值优先；本次值为空时，Repository 按当前 FIT-AP 资源、相同 `ap_uuid` 的 `ap_entities`、资源历史和资源快照顺序恢复最后有效值。恢复会记录 `FIT_AP_STATIC_IDENTITY_PRESERVED`，但不会把历史值伪装成本次 AC 命令的新观测，也不会从外观像 MAC 的 AP 名称推导物理 MAC。

当离线行同时缺少 UUID、序列号和 MAC 时，名称连续性只用于同一 `ac_device_uuid` 的本次 FIT-AP 资源写回：本批次名称和历史候选都必须唯一，双方都有 APID 时还必须一致。同名歧义或 APID 冲突会保留为新身份并记录诊断，不选择第一条候选；该规则不进入 AP Identity 查询或 MESH Peer 匹配。

页面与导出使用只读的重复记录投影：同一 AC 内 MAC 或序列号明确相同的资源，以及唯一强身份记录对应的同名空身份记录，会合并为一条展示记录，并优先保留完整运行态、Radio、LLDP 和光衰字段。该投影不删除 `ac_fit_ap_resources`、未认证快照、历史或 raw；同名但存在不同合法 MAC/序列号，或多个同名空身份记录，仍分别展示并等待身份事实补齐。

运行态字段仍以本次事实为准。离线 AP 的 `ap_ip` 清空，已有 Radio 状态落为 `Down`，不保留旧信道、带宽、功率或客户端数；物理 AP MAC 和 UUID 保持稳定。已有“当前资源 MAC 为空但 entity/history/snapshot 仍有证据”的记录，会在下一次成功 FIT-AP 刷新中幂等恢复，不删除历史、光衰、LLDP 或 metadata。

FIT-AP 在线状态统一使用 AC 返回的明确运行态：`R/M`（运行/主）和 `R/B`（运行/备）为在线，其余非空状态为离线；`state`、`state_raw`、`state_display` 全部缺失时才显示未知。该判定由 Parser/Service 共享，AC 总览、FIT-AP 列表、轨旁逐站统计、离线台账和导出不得分别维护另一套状态集合；原始状态和 raw 回显继续保留，不因展示映射被覆盖。

## 光衰关联规则

AC 管理 / FIT-AP 资源及其详情、资源 XLSX 复用 `compute_ap_status`、`compute_switch_status` 与 `classify_optical_health()`。AP 侧和交换机侧最新有效 Rx 使用同一业务门限：任一侧严格低于系统光衰告警阈值（默认 `-13.99 dBm`） 即为“光衰大”，等于或高于门限为正常；只有两侧均有有效正常数据时综合状态才为正常，一侧缺失时为“光诊断未采集”或数据不完整。Tx 不使用该接收光门限。数值越界优先于后端陈旧的 `normal`，但不会写回资源表、光衰历史或设备原始告警；后端明确的无光、链路断开或模块异常继续保留。空字符串、占位符或非法数值不能默认为正常，Vue 展示后端计算的业务状态和门限。

型号去除首尾空格并忽略大小写后等于 `WA6522` 时，`optical_applicable=false`，AP 侧、交换机侧和综合状态均固定为 `not_applicable` / “不适用”，说明为“该型号使用网口接入，不适用 AP 光模块光衰检测。”。该型号不执行双侧 Rx 门限，不使用交换机 Rx 回填 AP Rx，也不进入关联光衰异常数量、异常筛选或异常导出；详情保留光衰区块但使用中性状态。

2026-08-06 Electron 真实局点人工验收确认：`WA6528X-E` 样本的 AP Rx 为 `-7.72 dBm`、交换机 Rx 为 `-19.10 dBm` 时，交换机侧和综合状态均显示“光衰大/严重告警”。该证据只覆盖本次双侧光衰展示与聚合规则，AC/FIT-AP 其余全量现场工作流继续保持待验收。

AP 在线状态和光模块健康状态是两个独立维度：在线 AP 的一般/严重光功率告警同样进入 AC 当前异常和概览；轨旁 AP 业务只把该结果作为“AP 设备模块状态”展示，不直接用它代替 AP 业务光衰。离线 AP 的正常光功率不会伪造为 AC 光衰异常。Web 展示状态为：

| 状态 | 含义 |
| --- | --- |
| `normal` | 已有数据且阈值结果正常 |
| `warning` | 最新有效样本为关注、提示或一般光功率告警 |
| `critical` | 最新有效样本为严重告警、链路异常、链路断开或无光 |
| `no_data` | 没有可用光衰结果，或设备明确返回无光模块 |
| `not_applicable` | AP 型号不适用 AP 光模块诊断；当前为 `WA6522` |

“关联光衰异常”只统计 `optical_applicable=true` 且 `data_freshness=fresh` 的 `warning` 和 `critical`，按 AP 身份去重；同 AP 多个异常接口仍保留全部明细。当前有效期为 24 小时，超期样本标记 `stale`，保留在历史中但不作为实时正常或当前异常计数。设备明确返回 `no_module` 时显示“无光模块”，不计入光衰异常；缺少数值且没有明确异常证据时返回 `no_data`。详情页同时展示 AP 在线状态、光衰判定、告警等级、原因、数据状态与最近更新时间。

## 配置查看

配置列表仅包含当前局点中 AC 对应的 `config_snapshots`。API 不返回绝对路径，只返回 `snapshot:<id>` 和文件名。正文继续调用现有 `extract_h3c_configuration_body`，差异继续调用 `compare_config_text` 和 `build_side_by_side_rows`，没有改变配置裁剪或 diff 算法。

正文单次最多返回 200,000 字符，页面默认按 100,000 字符分块加载；diff 选择时加载一次，不轮询。对比响应按同批次 running/saved 快照 ID 与受控局点相对路径读取，返回左右完整清洗正文、标签、结构化行、计数摘要和兼容 `raw_diff`；Renderer 不解析 Unified Diff 还原正文。缺失、失败或 0B 快照不会打开空白对比器。

AC 页面通过本域 Adapter 转为 `SharedConfigDiffModel`，与配置采集中心共同使用 `apps/desktop_renderer/src/components/config-diff/ConfigDiffViewer.vue`。共享 Viewer 统一 Monaco Worker、Model 生命周期、并排/内联、换行、导航、明暗主题、大文件保护和结构化降级，但不依赖 AC 或配置采集 Store/API。当前 `config_snapshots` 没有任务 ID 字段，DTO 的 `task_id` 保持空值，不从文件名或路径猜测任务关联。

## API 与受控刷新边界

```text
GET /api/ac-management/summary
GET /api/ac-management/aps
GET /api/ac-management/aps/{ap_id}
GET /api/ac-management/aps/{ap_id}/radios
GET /api/ac-management/aps/{ap_id}/lldp
GET /api/ac-management/aps/{ap_id}/optical
GET /api/ac-management/optical-anomalies
GET /api/ac-management/config-snapshots
GET /api/ac-management/config-snapshots/{snapshot_id}
GET /api/ac-management/config-snapshots/{snapshot_id}/diff
POST /api/ac-management/refresh/fit-ap
POST /api/ac-management/actions/plans
POST /api/ac-management/actions/plans/{plan_id}/confirm
POST /api/ac-management/actions/plans/{plan_id}/execute
GET  /api/ac-management/actions/plans/{plan_id}
GET  /api/ac-management/actions/plans/{plan_id}/audit
POST /api/ac-management/fit-aps/omnipeek/preview
GET  /api/ac-management/fit-aps/omnipeek/preview/{task_id}
POST /api/ac-management/fit-aps/omnipeek/export
POST /api/ac-management/fit-aps/export
GET  /api/ac-management/fit-aps/omnipeek/preferences
PUT  /api/ac-management/fit-aps/omnipeek/preferences
GET  /api/ac-management/fit-aps/omnipeek/artifacts/{artifact_id}/download
GET  /api/ac-management/fit-aps/artifacts/{artifact_id}/download
GET  /api/ac-management/fit-aps/external-terminal/options
POST /api/ac-management/fit-aps/{ap_id}/external-terminal

# deprecated 底层 Mesh-Link 契约；不再对应 AC 用户页面
GET /api/ac-management/mesh-links/summary
GET /api/ac-management/mesh-links/current
GET /api/ac-management/mesh-links/mrs
GET /api/ac-management/mesh-links/mrs/{mr_id}
GET /api/ac-management/mesh-links/snapshots
GET /api/ac-management/mesh-links/raw-tail
POST /api/ac-management/mesh-links/refresh

# 正式列车在线入口
GET  /api/rail-transit/train-online/trains
GET  /api/rail-transit/train-online/trains/{train_id}
GET  /api/rail-transit/train-online/trains/{train_id}/events
POST /api/rail-transit/train-online/refresh
GET  /api/ac-management/web-tasks/{task_id}
POST /api/ac-management/web-tasks/{task_id}/cancel
POST /api/ac-management/web-tasks/recover
```

Mesh-Link `refresh` 只接受 `controller_id` 和 `include_switch_history`。请求不能携带命令、用户名或
密码；Vue 不连接设备，Worker 从当前局点设备库读取受控凭据，固定执行：

```text
screen-length disable
display clock
display wlan mesh-link ap
display wlan mesh-link ap all  # V5 不支持默认命令时的只读兼容回退
display wlan mesh-link switch-history  # 仅布尔开关启用
```

没有地面无人值守常驻 Poller 时，接口继续创建或复用原 `ac_mesh_link_refresh` 一次性 Task：单次建立
连接、采集快照并关闭，供人工刷新、单次诊断和非无人值守场景使用。已有相同控制器的
`ac_mesh_link_resident_poll` 时，接口不创建第二个 Task 或 SSH 会话，只向现有 Worker 写入立即轮询
请求，响应返回 resident `task_id`、本次 `request_id`、`task_mode=resident` 和“已请求常驻 AC 会话
立即刷新”。两种模式共用 `AcMeshLinkSnapshotCollector`，生成相同的 raw、parser 版本和快照结构。

常驻 Poller 仅由地面无人值守 Supervisor 管理，每台 AC 一个受控 Worker 和一个活动 SSH 会话；同一
连接内周期采集，连接失效时在同一 Task 内重连。上述 Mesh-Link 契约不存在固化 AP、`save force`、
远程登录、任意命令、SNMP SET、删除或配置下发接口；AC/FIT-AP 页面写动作只允许
`ACTION_DEFINITIONS` 中两项固定计划，不复用 Mesh-Link 接口。

AC Web 动作计划的 `status` 查询以 Task Center 为执行结果权威，但 GET 计划和审计接口只读查询，
不会为了把 Task 的终态回填到计划 JSON 而产生写入。返回同时包含 `stored_status`、
`effective_status`、`reconciliation_status`、`reconciliation_reason` 和 `evidence_level`：
只有同一 `task_id`、同一 `site_id`、`owner=web_ac`、`source=local`、受控任务类型且结果
`plan_id` 精确匹配（或保留有强 Task 作用域证据）时，Task 的完成、失败、取消或活动状态才可
作为有效状态。Task 缺失、已被 tombstone 清理、局点/身份不匹配或证据冲突时显示
`UNKNOWN_OR_UNVERIFIED`，不推断为失败或完成，也不重新执行设备命令。刚提交任务的短暂启动竞态
只在计划内提交时间窗口显示 `EXECUTING`。AC Web 动作 Task 创建时会保留受限的 `plan_id` 关联证据；
Task Center 的完成、失败、取消事件、孤儿恢复、局点切换，以及终态 Task 清理前，均由 AC Web 生命周期订阅者
自动调用逐计划协调，在删除终态快照前尽可能保存 `status_reconciliation`；清理前协调失败时保留该 AC Task 证据。
未带 `plan_id` 的旧 AC Task 只做有界且唯一的 `task_id` 反向关联，无法核验时也保留证据。该协调仍只写入已验证的终态，
不会重新执行设备命令，也不会把 Task 状态改回活动态。显式
`POST /api/ac-management/actions/plans/{plan_id}/reconcile` 保留为有界的人工或诊断重试入口；历史
Task 已被清理且没有已保存终态审计时，仍显示 `UNKNOWN_OR_UNVERIFIED`，不补写旧计划。

原始回显位于当前局点 `files/rail_transit/ac_mesh_link/snapshots/<session_id>/raw/`。Worker 先在 `.staging` 完整写入 UTF-8 raw 和无绝对路径的 metadata，再原子移动到正式目录并在单个 SQLite 事务中写入结构化快照。数据库提交失败时 raw 转入受控 `failures/<task_id>`，最新成功快照保持不变。命令明确返回零条链路时生成有效空快照；空回显、命令错误或格式无法识别时任务失败，不把全部 MR 改成离线。

## 尚未完成或验收的 Electron 能力

- 动作页只把 `plan_id` 写入 `localStorage`，UI 和日志不展示 `confirm_token`；但当前 `AcActionPlanDTO` 仍把 Token 返回 Renderer，前端确认请求从内存 plan 回传。该实现尚未满足“Renderer 永不接收确认 Token”的严格边界，需后续改为服务端短期绑定或等价方案；修复前不得描述为 Token 完全未暴露给前端；
- FIT-AP 资源 XLSX 已接入 Export Process、`WebArtifactStore`、任务中心和共享用户目标协调器：Electron 在创建任务前通过 Preload Bridge 打开系统保存对话框，Artifact 完成后用预选目标、大小与 SHA-256 落盘；取消不创建任务，失败不删除 Artifact，可在任务中心重新选择位置。浏览器通过 Artifact 响应启动下载但不宣称验证本地落盘。固定样例已通过 openpyxl 结构校验，但真实局点 145 AP/290 Radio、WPS/Excel/LibreOffice 打开和 Electron 系统保存对话框仍待人工验收；详情页 Radio/LLDP/光衰历史独立 XLSX 仍未实现。批量删除、详情元数据保存及历史查看已进入永久链。AP 点表导入已归并到“轨道交通 / 基础资料”的统一预览、合并和审计链，AC 页不再显示独立导入入口；
- AC OmniPeek NAM 已接入共享 Export Process、`WebArtifactStore` 当前局点 `trackside_ap_outputs` 受控根、统一任务中心和 Electron 受控另存为；仍需用现场 OmniPeek 验证实际导入结果；
- 旧版 FIT-AP 登录凭据保存实现已废弃；当前 FIT-AP 外部终端固定生成 SecureCRT `/TELNET <AP_IP> 23`、Xshell `-url telnet://<AP_IP>:23` 或 PuTTY `-telnet <AP_IP> -P 23`，即使外部终端配置启用“启动外部终端时传递密码”也不会传递 FIT-AP 用户名或密码，也不会查询设备管理中的同 IP 记录。真实 AP 可达性和三类终端版本兼容仍需人工验收；
- AP 扩展信息导入和重命名命令导出由轨道交通基础资料统一承载；AC 侧不提供第二套入口。基础资料联动详情使用规范化 MAC 唯一匹配得到的 FIT-AP/AC ID，重复 MAC 不自动择一；
- 配置采集任务属于配置采集中心的对等范围，不在 AC 页扩展新设备命令；
- Electron 原生另存为、打开文件/目录和真实 AC 工作流人工验收。

上述未覆盖的写动作、导出、外部终端和 Electron 原生动作仍保持 `PENDING_REAL_DEVICE` 或
`PENDING_NO_ENV`，不得标记 `COMPLETE`。HZ10 的 AC/FIT-AP 只读采集、FIT-AP Telnet/23
和相关 GUI 查看/刷新已有 `MANUAL_ACCEPTANCE=PASS` 的限定范围证据；connection-record、
radio type 和整条设备链路不再笼统归为 pending，具体拆分见[真实设备能力矩阵](../development/REAL_DEVICE_CAPABILITY_MATRIX_20260920.md)。

## 定向验证

```powershell
.venv\Scripts\python.exe -m pytest tests/test_ac_management.py tests/test_ac_domain_job.py tests/test_ac_application_job_contract.py tests/test_ac_api_feature_contract.py tests/test_ac_export_contract.py tests/test_ac_desktop_action_contract.py tests/test_ac_management_web_api.py -q
.venv\Scripts\python.exe -m pytest tests/test_fit_ap_resource_export.py -q
.venv\Scripts\python.exe -m pytest tests/test_ac_mesh_link_refresh_service.py tests/test_ac_mesh_link_refresh_job.py tests/test_ac_mesh_link_refresh_api.py -q
.venv\Scripts\python.exe -m pytest tests/test_ac_mesh_link_query_service.py tests/test_ac_mesh_link_web_api.py -q
cd apps/desktop_renderer
pnpm exec vitest run src/views/ac-management/AcManagementView.test.ts src/views/ac-management/AcManagementView.behavior.test.ts src/stores/acManagement.test.ts src/api/acWebParity.test.ts
pnpm exec vue-tsc --noEmit -p tsconfig.app.json
```

自动测试不连接真实 AC。没有对应现场证据的能力仍标记 `PENDING_REAL_DEVICE`，不得用 Fake 结果替代现场验收；HZ10 已通过的只读子能力仅限其记录的站点、设备和版本范围。
