# 配置采集与快照对比

## 功能与入口

Electron 页面 `/config-center` 负责 H3C/Comware 配置采集、保存配置、快照查看、双文件对比和导出。Vue 只提交设备或快照 ID；设备连接、配置命令、文件读取、差异计算、删除回滚和导出均由 Python Application Service、Job Center 与 Export Process 执行。

状态为 `IMPLEMENTED_UNVERIFIED`：自动化已覆盖页面选择、任务、差异、Monaco 生命周期和 Artifact 契约，但尚不能替代真实设备采集、桌面文件保存、Electron 离线运行和大配置人工验收。

## 快照与选择规则

- V2 原生历史表提供双快照勾选，按当前运行 / 保存类型和勾选顺序作为左右输入，差异 TXT / JSON 导出使用同一组精确设备、管理地址和任务 ID。勾选一条、超过两条、重复任务、非完整快照或来自旧历史表的行时禁用对比，不使用隐藏的手工选择替代。设备、地址、类型切换及刷新清空表格勾选，显式手工左右选择仍可跨设备保留；清空勾选后恢复手工对比。勾选变化会取消旧对比，迟到结果不显示、不导出。此入口不新增批量 ZIP 或删除能力。

- V2 单快照回放及两侧对比接收差异结果时，逐行核对左右正文、连续行号、完整覆盖和新增 / 删除 / 修改块摘要。只有相同前缀的截断明细、正文错配、跳行或错误摘要不能作为已核验差异展示，也不能提供该结果的导出。验证仅检查后端结果一致性，不在 Renderer 重算差异。后端明确返回 comparison=null 的超大配置仍可分别查看正文，不报为配置相同。缺失原文继续拒绝，不以空字符串补齐。

- V2 原生快照历史按采集时间、任务 ID 降序，每次读取 100 条。点击“加载更早历史”按最后一条的精确时间和任务 ID 继续，旧快照仍可查看、加入两侧对比并导出。设备、地址或启动实例变化时取消旧分页请求并清空历史。刚好整页时允许再读取一次空页以确认末尾，不以扩大单次读取上限替代分页。
- V2 原生工作区切换运行 / 保存配置类型时，立即清空单快照正文并取消未完成的正文读取。类型切换后又切回也不接收旧响应，必须重新点击查看，导出使用这次读回的快照及类型。类型无关的历史分页、手工左右选择与已经核验的两侧差异保留。

- `running`、`saved` 和 `diff` 是独立快照类型；切换设备或类型会清空当前表格勾选，避免复用不可见的旧选择。切换时取消旧的快照读取，只显示当前设备和类型的结果。读取失败可在快照表内重试。
- V2 原生批量结果中，已确认完整快照的地址行可直接“查看本次快照”。读取使用该行的精确设备、地址和任务 ID；结果区展示正文自己的设备、地址和任务 ID，导出使用已读回正文身份。部分成功批次可逐项查看已成功快照。仅原始响应和失败项保留原状态。迟到响应在批次或局点实例改变后丢弃。
- 批量任务有 Raw receipt 时，可在原地址行另存完整 Raw，包括 RAW_ONLY 或失败结果。保存使用精确 Task、Session、当前局点和 receipt SHA-256，由既有 Tasks/History Raw 路由复核；批次或证据行改变时不展示旧保存反馈。
- V2 配置采集按响应行开头识别命令拒绝信息，配置字段中的 `description ERROR: uplink`、`description unknown command counter` 等文本保留原文，不因此降级为仅原始响应。分页标记和真实命令拒绝仍阻止发布完整快照；原始回显始终先持久化，再进行正文投影和历史读回。
- V2 原生工作区监听 Runtime 配置变化。固定局点更换启动实例时，取消旧列表、设备、历史、内容和差异请求，清空设备目标、已打开快照及两侧对比选择，再按新实例读取；因此不得继续显示旧 launch 的快照内容。
- H3C `FIT-AP` 的配置采集使用已配置的 Telnet，仅生成 `running` 快照。设备任务支持版本查询、接口摘要和运行配置采集。混合目标中，设备能力之外的任务按设备标记为跳过。
- 设备列表默认只显示 `work_scope_status=included`；切换“包含暂不参与”后可查看 `excluded` 设备，用户按设备 ID 明确选择时仍允许手动只读采集。
- 勾选恰好两条快照时，当前勾选直接成为可见的左右对比对；也可用“设为左侧/右侧”跨设备保留两个手工选择。
- 勾选一条时不能启动对比；勾选超过两条时对比与差异导出禁用，但批量 ZIP 导出和删除仍可使用全部勾选项。
- 左右快照 ID 相同视为无效。不同设备允许对比，标题必须显示“设备名 · 类型 · 时间”，不能只显示文件名。

## 对比流程

`config_compare_snapshot_pair` Job 按快照 ID 在当前数据根内解析安全文件引用，读取文本并计算完整差异。Worker 终态事件仍返回有界的 `left_text`、`right_text`、`diff_rows`、`raw_diff` 预览、完整 `diff_summary`、原始长度、行总数、截断/省略标记、左右标签和左右快照 ID；完整统一 Diff 写入受管 `.diff` Artifact。配置任务单条详情 API 会按左右快照 ID 重新读取受管快照并展开完整 `left_text`、`right_text`、`diff_rows` 和 `raw_diff`，页面展示 focused 终态差异时使用该完整详情。页面默认使用只读 Monaco Diff Editor 展示完整任务详情；“差异明细”保留完整详情内的左行号、左文本、状态、右行号和右文本，并支持全部/新增/删除/修改过滤。上一处、下一处由当前返回的 `diff_rows` 生成目标，不使用 Monaco 内部命令作为业务事实。

结果使用显式的内容/差异状态，不以非空字符串判断任务是否有效。空文件作为真实空内容处理；两个相同文件返回零处差异并仍显示只读对比器；跨设备文件保持各自标签。文件缺失、引用越界、读取失败或快照不属于当前局点时任务失败，不回退到任意本机路径。

配置正文的业务裁剪由 Python `extract_h3c_configuration_body()` 完成。当前实现清理设备文本后，从首个独立 `#` 截取到最后一个 `return`（包含两端）；找不到完整边界时走 fallback 清理。它没有实现“从 `display version` 到末尾最后一个 `#` 前”的规则。若该规则仍是产品要求，需要修改服务与 fixture，不能只改 Vue 或文档。修改时必须覆盖空文本、相同文本、尾部提示符和多段 `#`。

当前页面使用设备表、快照表和结果卡片布局，没有传统左侧树。设备选择卡片提供收起/展开操作，收起时保留设备及地址选择并隐藏设备表，展开后恢复；结果区和代码区可滚动。

## Monaco 展示边界

- 使用官方 `monaco-editor 0.56.0`，只注册随 Web 构建产物离线提供的基础 `editor.worker`；不打包 TypeScript、JSON、CSS 或 HTML Worker，不使用 CDN、远程 Worker、Blob URL 或 Electron Bridge。
- Monaco 和 Worker 加载器按需分块；没有合法差异结果时不加载、不创建 Editor。配置 Model 使用可追踪且不冲突的 `netconsole://config-diff/...` URI，语言固定为 `plaintext`。
- 编辑器固定 `readOnly` 和 `originalEditable: false`，支持并排/内联、自动换行、浅色/深色主题即时切换；主题更新不重建任务、全文或 Model。
- 新结果只在左右文本或比较身份变化时更新/替换 Model。清空结果、组件卸载和路由退出会释放 Editor、Model、差异订阅、主题监听和 `ResizeObserver`；KeepAlive 停用时暂停环境监听，激活后重新布局。
- Monaco 初始化或 Worker 加载失败时自动切到结构化差异明细，保留后台摘要、导航和 Artifact。Worker 终态事件按 JSON ASCII 转义后的字节预算截断，不能用提高 1 MiB 协议上限代替单任务详情展开；预览正文带截断说明，结果字段保留原始长度和省略数量。
- `diff_summary`、单任务详情展开后的 `diff_rows/raw_diff` 和完整 Artifact 继续以 Python Job/Service 结果为准；Monaco 自身的渲染差异不回写业务摘要，也不参与配置合规、保存、合并或下发。

## 安全、恢复与导出

- 前端不提交设备命令、密码、服务端路径或任意文件路径；Monaco 只消费任务结果中的安全文本和标签；`save force` 走独立计划/确认链路。
- 采集、读取和对比使用普通 Job；ZIP 与差异文件使用 Export Process，临时文件完成后原子提交。
- 配置采集在连接尝试、设备命令和快照写入前检查取消。命令异常时释放当前连接并结束采集。已经开始等待的命令在回显或读超时后响应取消。任务中心的配置采集与备份使用任务设置的单条命令读超时。配置中心直接采集沿用会话准备 60 秒、配置读取各 180 秒的默认值。
- 用户主动导出配置差异或快照 ZIP 时，Electron 在创建 Export Task 前先选择最终路径；取消不创建任务。Artifact 完成后通过任务绑定写入预选路径，不再弹第二次窗口；保存失败保留 Artifact，可在 Task Center 重新选择位置而不重新生成。
- 单个已有配置 Artifact 和历史任务没有预绑定路径，只在用户点击下载/另存时打开一次 Save As。页面恢复历史任务不会自动弹窗。
- 删除先把文件移入受控隔离区，再更新数据库；数据库失败必须恢复文件。确认 Token 有局点、摘要和有效期约束，不写日志。
- 页面重载后从 Task API 恢复活动任务；关闭页面不停止后台任务。原始回显、快照和 Artifact 仍由 `PathResolver` 管理。

## 验收

定向检查至少包括：两条勾选可对比、跨设备手工左右选择、设备/类型切换清空勾选、超过两条只影响对比、空/相同/不同文件、裁剪边界、Monaco 并排/内联和换行、主题切换、结构化明细与导航、初始化失败/大文件降级、重复打开/清空后的资源释放、导出、删除回滚、取消与恢复。

相关路径：

- `apps/desktop_renderer/src/views/config-collection/`
- `apps/desktop_renderer/src/components/config-diff/ConfigDiffViewer.vue`
- `apps/desktop_renderer/src/components/config-diff/ConfigMonacoDiff.vue`
- `apps/desktop_renderer/src/views/config-collection/configDiffAdapter.ts`
- `apps/desktop_renderer/src/platform/monacoEnvironment.ts`
- `src/netconsole/services/config_collection_web_service.py`
- `src/netconsole/services/config_lifecycle_service.py`
- `src/netconsole/services/job_center/handlers/config_jobs.py`
- `tests/test_config_collection_web_api.py`
- `apps/desktop_renderer/src/views/config-collection/ConfigCollectionView.test.ts`

提交 `631a52e1` 修复了“两条已勾选快照未成为实际对比输入”的状态问题。`display version -> 末尾 #` 裁剪仍未实现；真实设备、Electron 离线加载与大配置人工验收完成前不得提升为 `COMPLETE`。
