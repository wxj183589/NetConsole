# 设备管理页面

## V2 设备档案 CSV

整数设备台账保留“导出 CSV”的当前筛选范围。勾选设备后可独立使用“导出勾选 CSV”，最多 100 台，包含跨页保留的明确选择，使用设备整数 ID 和当前局点、启动身份固定范围，不叠加当前筛选。后端在同一次只读 Static 快照中核对全部 ID，缺少任一项时拒绝导出。两种入口均使用原有 Native Save As，取消不请求数据，仅确认保存后提示成功。选择、筛选或局点变化时，旧操作回执不会显示到新范围。已提交的 Native 保存保持原范围，不新增 IPC 中断语义。

本地勾选依赖当前局点读取范围，不依赖设备写权限。只读台账同样支持跨页勾选与既有 CSV 保存，编辑、退役和组织调整继续使用各自写授权。写权限失效时保留可读选择，局点或启动身份切换、列表读取失效和设备资料变化仍按原选择边界清理。

导出保持现有 CSV 字段、完整管理地址、UTF-8 BOM、公式注入防护和 16 MiB 限制，不包含凭据。Excel 工作簿导出尚未接管，四列 XLSX 文件仅为导入模板。

V2 批量导入的预览同时绑定目标组织节点及其完整祖先链。父级改名后须重新预览，其他无关组织改名不影响该预览。弹窗显示的组织路径变化时立即使旧预览失效，确认或运行能力复核中的旧结果不能继续触发新建。此规则只影响批量新建预览，不修改设备身份、既有组织或采集授权。

导入错误条目可点击定位并选中当前可编辑表格的对应物理文本行，保留表头、空行、引号和换行的行号。Excel 列重排后的原单元格坐标继续显示，编辑区使用转换后的标准四列。修正文本后旧预览立即失效，须重新预览全部记录。提交期间目标变化时，旧冲突回包不重新附着到当前表格，即使随后恢复原目标也一样；不提供跳过错误行或覆盖既有设备。

选择格式错误或超过 1 MiB 的工作簿时，在替换当前内容前拒绝文件，不上传、不清空已有草稿、工作表及有效预览。文件选择器仍清空以允许重新选取；已有预览只可提交其原表格和目标组织。通过本地文件校验后，继续沿用完整的工作簿读取和后端导入校验。

## 当前状态

V2 FIT-AP 所属 AC 登记／更换弹窗在 AP 名称、组织、类型或原 AC 名称原位更新时立即废弃旧确认及待返回的运行能力检查。须重新打开并确认最新资料后才可调用既有归属 API；此规则不改变 Repository 身份、归属代次、地址或写入授权。

设备管理由 Electron 唯一桌面宿主中的 Vue Renderer 提供。基础台账和档案入口共用设备 UUID。人工桌面操作和真实设备采集状态保持 `IMPLEMENTED_UNVERIFIED / REAL_DEVICE_PENDING`。

## 页面入口

- `DeviceManagementView.vue`：设备台账、筛选、批量选择和档案跳转入口。
- `DeviceArchiveListView.vue`：`/devices/archive` 档案索引，与设备管理共用 `DeviceGroupPanel.vue`、分组统计和设备分页接口。搜索、分组及排序由当前局点服务端处理。列表返回时恢复本局点查询，切换局点重置。设备名称按 UUID 打开档案，分组写入仍由设备管理完成。
- `DeviceDetailView.vue`：`/devices/:deviceId` 技术档案路由，使用现有 `DeviceDetailPanel.vue`。

档案和设备管理复用设备 API 与 DTO。Renderer 只负责布局、筛选、分页、展示和轻量交互，不识别设备版本、不判断设备能力、不选择设备命令，也不直接访问 SQLite、SSH、Agent 或 Electron Main。

设备主列表、能力事实、详情分区和历史表格已迁移到 `NcDataTable`。表头/内容默认居中，描述和错误等长文本按列类型明确左对齐；列宽由公共文本测量、字段类型基线和可视区剩余空间共同计算，分区/历史偏好按 section/kind 隔离。设备主列表的正式 Electron 偏好键为 `device-management.device-list`，与设备详情各分区键隔离；浏览器开发模式使用相同公共实现的 localStorage 回退。设备主列表由系统名、分组、站点和主备地址共同拉伸，站点优先；复选框、登录协议、时间、状态和操作列保持边界。页面不再散写 Element Plus 列宽、`header-align`、`measureText()` 或平均分配算法。

主列表的分组、设备类型、厂商、建设阶段、工作范围和连接状态使用 `NcMultiValueFilter` 的 WPS 式多选，空数组代表全部，非空数组在同字段内 OR、不同字段间 AND。默认工作范围仍是“参与当前调试”；显式切换到“全部”才包含暂不参与设备。Backend 先计算全量筛选结果再进行分组优先/自然排序与分页，不按当前页二次筛选；按站点保留筛选条件但不保留设备勾选。CSV / SecureCRT 的当前筛选导出携带相同分类参数；连接状态按提交时服务端匹配 UUID 固定快照，避免异步导出扩散范围。旧单值 API 保持兼容，编辑表单、操作协议、排序方式等互斥选项仍单选。

## 读取与刷新顺序

1. 打开档案时只读取数据库中的最近 overview 快照，不立即连接设备。
2. 页签只按 overview 返回的 `visible_sections` 显示；接口、光模块、LLDP、配置、任务和关联业务在首次激活时懒加载。CPU/内存只保留在 overview 基础摘要中。
3. 历史和大表使用服务端分页、筛选与受控详情接口，不一次性返回全量数据。
4. “刷新全部”提交稳定 Operation ID `device.inventory.collect`，由 `DeviceOperationService` 进入现有 Task Center；页面不建立第二套任务状态。
5. 当前设备详情通过共享 Task Store 轮询任务状态。任务进入 `COMPLETED`、`FAILED` 或 `CANCELLED` 后，页面重新读取 overview 和已经加载的页签。
6. 页面切换设备、页签或筛选时使用 generation 避免旧请求覆盖新状态；卸载时释放 polling、请求状态和图表/观察器资源。

接口、光模块和 LLDP 当前快照默认复用 `src/netconsole/utils/interface_sort.py`
的接口名自然排序规则，并在 SQLite 查询中对完整筛选结果排序后分页。接口与光模块
按接口名升序；LLDP 依次按本地接口、邻居系统名、邻居接口和稳定记录 ID 排序，本地
接口和邻居接口都按数值层级比较。页面主动选择受支持的其他列时改用服务端全局排序，
取消列排序后恢复上述默认顺序；刷新、筛选和分页不在 Renderer 中对当前页二次排序。

设备列表请求失败时，页面保持错误状态，不把失败误显示为“当前没有设备”或空列表。Backend
会把 SQLite 异常映射为结构化错误：迁移未完成使用
`DEVICE_DATABASE_SCHEMA_NOT_READY`，锁库使用 `DEVICE_DATABASE_BUSY`，权限/只读、
完整性、磁盘 I/O 和未分类异常分别使用对应的 `DEVICE_DATABASE_*` code。Renderer
显示后端返回的安全 `message`；本机路径、SQL、堆栈和设备凭据只写入 Backend
诊断日志，不进入 API 响应。数据库迁移发生在局点激活和服务装配阶段，列表查询不会
在请求中重复执行迁移。

设备主列表的默认排序由 Backend Service 在完整筛选结果上执行，固定为
`COCC > BOCC > 车站 > 车载-MR > 车载-SW > 其它分组 > 未分组`，组内按设备名称自然排序，
再执行分页。`车载-3SW` 等历史分组名只在排序比较时归一化为车载-SW，原始显示名称和数据库值不变。
用户通过排序控件选择其他字段后使用对应的显式排序；刷新页面重新使用默认排序，Renderer 不对当前页二次排序。

## 新增/编辑表单连接测试

- SSH 已启用且地址、端口、用户名和认证信息有效时，可在不保存设备的情况下提交真实连接测试；测试按钮在任务运行期间保持 loading，并保留“打开任务中心”入口。
- 编辑已有设备时，密码留空且未勾选清除会由 Worker 按 `device_uuid` 解析已保存凭据；输入新密码只用于本次测试，不写回设备数据库；显式清除且没有新密码时拒绝提交。
- 非敏感表单字段进入安全 Job 参数，临时密码只走共享 Job Runtime 的一次性敏感 bootstrap。任务结果在弹窗内显示安全消息、失败分类和耗时，成功不会自动保存，失败不会清空表单。
- SSH 测试复用现有 Netmiko/隧道执行器，覆盖参数校验、凭据解析、连接、握手、认证、会话验证和终态阶段。自动测试已覆盖成功、认证失败、超时、拒绝、凭据不落盘与异常恢复；真实 H3C MR 仍需现场验收，因此模块状态保持 `IMPLEMENTED_UNVERIFIED / REAL_DEVICE_PENDING`。

## 已保存凭据查看与保存

V2 设备详情的 SSH 配置回执只更新发起时的详情。切换设备、局点或启动身份后，即使返回原设备和局点，旧请求的成功、失败与异常提示也不会显示到当前详情；重新打开 SSH 配置仍使用当前设备与管理地址整数 ID，不改变凭据保存和授权流程。

- 普通列表、详情和 `edit-profile` 响应只返回用户名及 `*_secret_configured` 状态，不返回密码或 SNMP community。
- Electron 本机用户点击对应眼睛按钮后，页面才通过隐藏的单字段 reveal API 读取已保存值；该接口同时要求 Desktop 运行模式、`127.0.0.1` 和有效短期桌面会话，Server、远端地址或未认证请求一律拒绝。
- 关闭或取消编辑器会清除 Renderer 内存中的本次读取值。眼睛按钮只读取当前字段，不批量返回设备全部凭据。
- 未查看且密码框留空时保留原值；输入新值时替换并复读确认；只有显式勾选“清除已保存值”才删除。旧数据库仅有 `username/password` 时兼容显示 SSH 用户名，保存后同步到正式 `ssh_username/ssh_password` 字段。

## 数据来源

| 页面区域 | 当前事实来源 | 说明 |
| --- | --- | --- |
| 概览 | `devices.db.latest_snapshot` | 平台、能力、统计、最近采集和来源元数据；不在开页时连接设备 |
| 接口 | `devices.db.interfaces.latest_snapshot` | 服务端分页和筛选；接口名称归一化由 Python 完成 |
| 光模块 | `devices.db.transceivers.latest_snapshot` | 功率、温度、阈值和告警来自已保存快照 |
| LLDP | `devices.db.lldp.latest_snapshot` | 公开本地接口、邻居系统名/MAC/接口/IP、关联状态和采集时间 |
| 配置 | Config Collection Application Service | 当前仅复用既有 H3C 配置快照、比较和下载契约 |
| 任务 | Task Application Service / `tasks.db` | 设备相关任务摘要、状态和 Task Center 跳转 |
| 关联业务 | 轨旁 AP、AC、Online MR Query Service | 只读关联现有业务事实，不在 Renderer 中拼接关系 |

每组数据应展示采集时间、来源和可用时的 Task ID。后端缺失值使用 `null`，页面显示“—”；合法的数值 `0` 必须保留，不能用伪造的零代替未知值。

LLDP 历史数据按公开 DTO 白名单消费，不进入任意原始对象透传链路。本项是公开契约收口，不执行破坏性 schema 或历史数据清理。

## 设备批次导入

- V2 原生设备批次导入可让用户从 Browser FileList 选择 `.xlsx`，或粘贴现有四列表格。只有一张可见工作表时直接读取；有多张时每批显式选择一张，切换工作表后必须重新预览，隐藏表不参与。空选择直接返回，处理后清空 input，同名文件可再次选择。
- `.xlsx` 限制为 1 MiB，所选工作表最多 100 行数据，表头固定为名称、类型、主地址、备用地址，只接受文本单元格，拒绝公式、宏和外部工作簿链接。Backend 在当前 V2 运行实例的本地只读请求中流式限制大小：未选表时列出可见表（多表时不返回 TSV），指定 `sheet_name` 时只转换所选表，再复用预览摘要和批量事务创建。
- 取消文件选择或文件校验/读取失败不会建立批次、不执行创建。预览期间表格或目标组织变化时清除预览，必须重新校验。

## CSV 导入导出

- 正式 33 列模板和导出在既有设备身份列后增加“建设阶段”“当前工作状态”“当前工作状态说明”；上一版 33 列“投运状态”模板及 30/28/21 列文件仍可导入。新建设备缺少这些列时默认 `unspecified / included`，更新已有设备时空单元格保留原值。字段可写稳定英文值或规范中文值，导出固定使用稳定英文值。
- 页面提供“批量更新设备”（仅更新）和“导入 CSV”（更新或新增）两个入口，均复用同一预检与任务链。匹配方式支持设备 ID、当前局点主地址和显式设备名称；按主地址模式优先使用行内设备 ID，其次原主用地址，最后当前主用地址，不会用名称猜测地址变更。
- 导入严格识别 UTF-8 BOM、UTF-8、GB18030、GBK，不使用 `errors="ignore"`。预览返回检测编码、SHA-256、新增/更新/无变化/未匹配/冲突/失败汇总，以及逐行匹配依据、原/新主地址、动作、错误码和中文说明。
- 空单元格保留数据库原值，用户名、密码、SNMP community 和隧道凭据不会被空值清除；只有统一明确标记 `__CLEAR__` 才执行清除。普通导出不包含明文秘密。
- 有非法 IP、文件内最终主地址重复、同一设备多行命中、未匹配更新或现有设备冲突时，确认按钮禁用。确认阶段在 `BEGIN IMMEDIATE` 事务内重新预检并整体提交；失败全部回滚。两台设备互换地址通过事务内安全两阶段更新完成，不关闭唯一索引。
- H3C 与 ZTE 可存在于同一个 CSV。存在无效行时仍展示全部已解析行，但确认导入保持单 SQLite 事务，不提供“忽略错误行”。
- 设备表格导出先确认明确范围：有勾选时默认 `selected`，无勾选时固定 `filtered_all`；范围 DTO 决定 Worker 使用 UUID 集合还是完整筛选查询，不受当前页分页限制。CSV 继续使用 UTF-8 BOM 和既有凭据开关。设备数据和模板都进入公共 Export Worker、Task Center 和 `WebArtifactStore`；分别使用 `web_export_device_csv`、`web_export_device_template_csv`，结果记录实际行数并提供受控 Artifact 下载。
- 设备数据和模板都先调用桌面 `chooseSavePath`；取消时不创建任务，确认后才提交任务并把 `task_id` 与本次另存为授权一对一绑定。页面只按该 `task_id` 等待 Artifact，完成后用 `destinationPath` 直接写入预选位置，不再弹第二次 Save As，也不自动打开任务中心。运行中绑定保存在 Renderer session store；授权失效时失败关闭，Artifact 继续留在 Task Center。
- Electron 保存始终流式写入同目录随机 `.part`，核对 Artifact 大小和 SHA-256 后复验目标仍与 Save As 选择时一致，再安全替换并 `stat` 最终文件；只有 Main 返回 `saved` 才显示真实文件名和所选目录。保存失败可重新选择位置并直接下载现有 Artifact，不重建任务。保存后的打开/定位仍只使用 Main 签发的短期 capability；Task Center 的“另存 Artifact”保留为历史任务恢复入口。

设备复制会保留稳定资料与凭据但清空副本主地址，随后打开编辑器要求填写当前局点内唯一的新地址；复制不能绕过数据库唯一约束。

## 建设阶段与当前工作状态

- `project_phase` 只描述建设归属，可选一期、二期、三期、其他和未指定；它不直接决定设备是否显示或采集。
- `work_scope_status` 只描述设备是否参加当前调试、采集和管理范围，可选 `included`（参与当前调试）与 `excluded`（暂不参与）。它不表示设备真实投运、连接、凭据或采集状态。
- 新建设备默认 `project_phase=phase_1 / work_scope_status=included`。已有数据库中的 `unspecified` 保留，需人工确认，不做全库自动迁移。旧数据库加法迁移保留 `operation_status*` 列并复制到新字段；已知旧状态使用明确映射，未知状态阻止迁移。迁移不扫描设备名称、编号、IP、站点或排序，不改变 ID、UUID、地址、凭据、任务和采集历史。
- 单台编辑、右键菜单和批量工具栏均可设置建设阶段与当前工作状态。批量更新使用一个 `BEGIN IMMEDIATE` 事务，目标 UUID 缺失或校验失败时整体回滚。工作状态变更可保存原因、更新时间和本机操作者标识。
- 设备管理和配置采集默认查询 `included`；用户切换“全部”或组合“一期 + 暂不参与”后仍可找到 `excluded` 设备，并可明确发起连接测试、详情刷新、配置采集和外部终端等手动操作。
- 自动候选调用必须显式传入 `work_scope_status=included`，执行前按同一事实复核；普通 Repository 查询、按 UUID 详情、历史和导入匹配不得全局过滤。建设阶段与当前工作状态可以独立组合，禁止按编号范围或 IP 自动推断。

## 厂商、角色和 Command Profile 边界

- 当前设备详情能够展示已入库的多厂商快照，并由 Python 对 H3C/Comware、Huawei/VRP、ZTE/ZXR10 等平台事实和接口名称做归一化。
- 通用设备详情刷新允许 H3C `switch` / `wireless_controller` / `mobile_router` + Comware，以及 ZTE `switch` + ZXR10 且命中可执行 Command Profile 的组合。
- 当前唯一稳定 Operation ID 是 `device.inventory.collect`；对应资源为 `resources/device_command_profiles.json`，已登记的 H3C 通用只读 Profile 包括 `h3c.comware.switch.generic.device-inventory.v1`、`h3c.comware.wireless_controller.generic.device-inventory.v1` 和 `h3c.comware.mobile_router.generic.device-inventory.v1`。无线控制器 Profile 复用已验证的 Comware 命令、parser/DTO contract 和逐命令失败继续语义，设备角色与 `device_uuid` 均保持不变。
- 未知或未验证厂商、角色、平台、Profile 必须失败关闭，不能回退执行 H3C 命令。软件版本未知时，也只有厂商、角色、平台精确匹配且资源明确允许的只读通用 Profile 才能执行。
- H3C AC 可执行通用设备详情刷新；FIT-AP 资源、AP/Radio、未认证 AP 和受控动作仍只属于 AC 管理。两类业务可复用同一设备记录，但通用刷新不会调用或复制 AC 专用采集链。H3C MR 的关联信息只读复用 Online MR Query Service，基础设备详情刷新使用独立 `mobile_router` Profile，不会把 MR 当作通用交换机执行命令。
- 通用 `device.inventory.collect` 保存概览事实、接口、光模块和 LLDP；命令不支持或单项解析失败时保留其他成功结果，并在采集记录中标记 `partial_success`。配置页继续读取 Config Collection 的既有快照，通用详情刷新不擅自增加完整运行配置命令。
- ZTE ZXR10 设备详情 Profile v3 固定执行版本、接口、VLAN、`show opticalinfo brief` 和两条 LLDP 只读命令，不下发未经确认的关闭分页命令，也不回退执行 H3C `screen-length` / `display` 命令。普通刷新默认不逐端口追加 `show opticalinfo <safe-interface>`；该命令仅保留为显式 opt-in 的受控诊断能力。采集先用 `show version` 确认 C89E 或 59X/5960X-ES，其他 ZXR10 型号在后续命令前失败关闭。
- ZTE 光模块状态统一为 `no_module / no_light / abnormal / normal`：模块离线时清空全部身份和功率字段；`Unknown` 或 RX 缺失时为 `no_light`，原因固定为“设备未返回接收光功率”；异常只使用设备返回的 RX/TX 低高阈值并按严格越界判断，等于低阈值仍正常，不进入通用 `-35 dBm` 兜底。旧快照在 Repository 读出时也使用同一规则；H3C 命令和状态规则不变。
- ZTE AC 和 ZTE 完整诊断包当前不支持；诊断任务返回“当前型号暂未适配诊断包采集”并记录跳过原因，不影响其他基础采集。Huawei 和其他未知厂商仍失败关闭。

## API 与 DTO

设备详情 API、分页和错误契约见 [Renderer API 客户端](../../api/README.md)与 [FastAPI API](../../../../../src/netconsole/backend/api/README.md)；Pydantic DTO 见 [API DTO 模型](../../../../../src/netconsole/models/api/README.md)，前端映射见 [Renderer 类型契约](../../types/README.md)。

普通查询响应不得包含设备密码、SNMP community、Token、服务端绝对路径或任意环境变量。唯一例外是上述本机桌面显式 reveal 动作，它只返回用户刚刚选择的单个凭据字段，不进入 OpenAPI、任务参数或日志。Artifact 只通过既有受控下载契约交给 Electron Main。

## 修改与验证

新增字段或页签时先更新 Python DTO/Application/Query Service，再同步 Router、TypeScript 类型、API client 和展示；不得在 Vue 中补设备版本、阈值或关联业务规则。新增用户可见文本进入 i18n，样式使用 Element Plus 和 NetConsole Design Token。

开发阶段只运行受影响的 Python API/Service、Vue 组件/路由定向测试。表格展示改动运行设备页面/组件 Vitest、公共表格测试、`vue-tsc` 和 UI Guard；全量测试、Electron Package Smoke 和多尺寸人工视觉矩阵只在最终集成组合执行。

## 相关文档

- [设备详情展示组件](../../components/device-detail/README.md)
- [设备管理文档](../../../../../docs/device-management/VENDOR_IMPORT_AND_COLLECTION.md)
- [命令参考与版本化 Profile](../../../../../docs/device-management/COMMAND_REFERENCE.md)

## 分组计数和设备型号

设备分组树的组内计数来自 `GET /api/device-management/groups`；全部设备和未分组计数来自 `GET /api/device-management/groups/totals` 的当前局点数据库聚合。这些计数包含暂不参与当前调试的设备，不受设备列表筛选或分页影响。计数请求失败时不显示虚假零值。设备 CRUD、分组移动、导入任务结束和局点切换后重新读取。

列表的 `model` 来源是已保存的设备采集事实快照，可能缺失或过期；没有快照时显示“—”，不从名称或地址推断。通用健康检查复用已登记的 `device.inventory.collect` 只读 Profile，只表达本次可访问性和已取得的受支持事实；连接测试结果、任务成功和已观测事实都不等同于设备整体健康。

## 连接状态语义

设备连接测试的任务终态与设备探测结果分开表达：

- `REACHABLE`：探测任务已完成且连接成功。
- `UNREACHABLE`：探测任务已完成，但目标超时、无路由、拒绝连接或 SSH 握手无响应。
- `AUTH_FAILED`：探测任务已完成，设备可达但 SSH/Telnet/SNMP 认证失败。
- `ERROR`：任务未能正常完成，例如启动、参数校验、Worker、命令或结果解析异常。
- `TESTING` / `UNKNOWN`：任务仍在执行 / 尚未执行。

任务摘要中的失败数字表示失败任务数，不代表失败设备数；同一设备的重复任务会分别计数。
设备管理页记录当次批量连接测试的 Task ID；任务进入完成、失败、取消或中断终态后，页面自动重新读取当前分页并保留筛选和选择状态，使“连接状态”和“最后测试时间”无需手工刷新即可更新。
凭据状态“可用”只表示所需字段已配置并通过本地校验，不代表设备登录已经成功；登录结果以连接测试状态为准。
