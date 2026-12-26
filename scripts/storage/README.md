# 存储审计与迁移脚本

V1 批量导入暂缓。`inventory_v1_v2_history.py` 和 `build_v1_v2_history_import_plan.py` 用于盘点与规划。转换、导入和对账工具仅保留为隔离验证依据，禁止在真实数据根执行写入。

本目录保存 SQLite 存储盘点和生命周期分析工具。脚本必须明确数据根、读写模式和回滚边界；不得把 Legacy external HistoryStore 作为迁移或维护对象。

`audit_engineering_state.py` 是只读盘点工具，不得访问或修改 `D:\NetConsoleData`。

## V1 设备与分组一次性转换

`convert_v1_device_static.py` 只读显式指定的单局点 `db/devices.db`，生成现有 schema-3 Static JSON，交由既有批准导入流程创建全新 V2 局点。它不写目标库、不合并现有局点、不恢复凭据，不按名称或 IP 匹配设备。

在仓库根使用项目 Python 并设置 `PYTHONPATH=src`，运行 `python -m scripts.storage.convert_v1_device_static <devices.db> --source-site <V1局点ID> --target-site <新的V2整数ID> --display-name <局点名称>`。默认只输出数量、类型缺口和源摘要。显式增加 `--output <项目Workspace内路径>` 才创建 JSON，已有文件拒绝覆盖。目标 ID 必须由正式导入流程确认可用。

运行前停止源写入。共用 `read_quiescent_sqlite` 入口在 Windows 固定路径与文件句柄并拒绝写入和删除共享。非空 WAL 或 Journal、活动写入者、硬链接、符号链接和 Reparse Point 均拒绝。静止 SHM 仅在 Windows 受保护读取时允许。源及各 sidecar 元数据在读取前后复核，源 SHA-256 在受保护回调内计算。不要复制或清理真实数据根或 sidecar 来满足此前置条件。

源仅允许 `D:/NetConsoleData-dev/sites` 或 Workspace 的 `test-data/NetConsole/_runs` 下的 `db/devices.db`。输出只能放在既有 `_runs/<task>/<run>/` 内，父目录必须已存在，文件以独占创建方式写入。生产根、其他 V1 局点、V2 根及 `D:/study` 均不能作为输出位置。输入和输出都在解析前检查路径祖先，拒绝链接与 Reparse Point。

所有分组的 `site_id` 必须与显式源 ID 一致。存在的 `site_meta.json` 若包含 ID 也必须一致。空分组必须有匹配的元数据 ID，禁止只凭目录名推断。元数据限制为 64 KiB，并检查读取期间变化。

设备保留原整数 ID，UUID 仅在内存验证唯一性。分组保留原 ID，转换为 `other`，统一挂到新增线路根下。V1 分组没有父级或类别字段，脚本不推断车站、车辆段和上下级。`AC/SW/FIT-AP/MR` 有精确类型映射，其余类型进入 `other` 并列入报告。主备地址逐条保留，重复名称或 IP 不合并。默认不增加 AC 关联；端口、轨道区间、车辆、历史和业务状态始终不在本转换范围。

同一静止源和相同参数生成字节一致的产物。重复执行正式导入必须遵循既有新局点不覆盖规则，不能借转换脚本覆盖或重建已存在的 V2 数据。定向测试为 `tests/test_v1_device_static_conversion.py`。

### 可选 FIT-AP 静态资料

显式增加 `--include-fit-aps` 或给 `convert` 传入 `include_fit_aps=True`，才会在同一次受保护的设备库读取回调内查询 `ac_fit_ap_resources` 与 `ap_entities` 的必要身份列。默认不查询两表，Static 字节和原报告格式保持不变。两表分别限制 50,000 行，超限拒绝转换。

每个资源行必须有唯一且逐字一致的 `ap_uuid`，对应唯一实体行。资源 `site_key`、实体 `site_key` 和 `site_id` 均须逐字等于显式源局点。双方 AC UUID 必须相同，且在原 `devices` 中准确对应 `AC`。双方 AP 名须相同且有效，物理 MAC 经格式归一化后须一致且为非零单播地址。同站重复 UUID、多个 UUID 认领同一物理 MAC、缺证或冲突均排除，不能按名称、IP、AC 原生 AP 编号或近似局点认领。只有实体、没有资源的行仅计数，不创建设备。

`devices.device_uuid` 与 `ap_uuid` 不具有默认相同的命名空间。源设备表存在任意 `FIT-AP` 时，额外 AP 资料因存量身份无法核实而全部排除，原设备转换保持原状。AP UUID 与其他源设备 UUID 字符串相撞时也排除，不复用原设备身份。

通过核验的 AP 按精确 UUID 排序，在原最大设备整数 ID 之后分配新 ID，`org_id=None`，仅新增 `fit_ap` 资料和 `fit_ap_ac` 关系。AP 观测 IP、在线状态、组名及位置不参与转换，不生成管理地址、Current、History 或采集状态。报告的 `fit_aps` 给出资源数、实体数、纳入数、排除数、按原因的资源排除计数及 `entities_without_resource`；报告不包含 UUID、MAC、AP 名或观测 IP。

每个排除资源行记录首个阻断原因。缺证分类为 `missing_ap_uuid`、`missing_entity`、`ac_identity_unconfirmed`、`ap_name_unconfirmed`、`physical_mac_unconfirmed`；重复或冲突分类为 `duplicate_resource_uuid`、`duplicate_entity_uuid`、`site_conflict`、`physical_mac_conflict`、`existing_fit_ap_identity_ambiguous`、`device_uuid_namespace_conflict`。`included + excluded` 必须等于资源行数。

### 内存设备身份对账

一次性转换工具可调用同模块的 `reconcile_device_identities`。调用者必须已获准读取显式源局点，并提供相同的源路径、源 ID、新目标整数 ID、显示名、原转换报告中的 `expected_source_sha256`，以及从该目标新导出的包含 site profile 的 `target_snapshot`。函数复用受保护源读取，检查源摘要未变化、UUID 唯一，并逐条核对所有转换 Static 记录。源摘要、目标局点或任一记录不同均拒绝。函数不打开或修改目标数据库。

若批准的转换启用了 FIT-AP，复核时也必须显式传入 `include_fit_aps=True`，以复核相同的 AP 资料及 AC 关系。该选项不会把 AP UUID 加入 `device_ids`，原设备 UUID 映射仍只来自原 `devices` 表，也不新增 AP 历史、主备地址或采集授权。

结果 `DeviceIdentityReconciliation` 包含源/目标局点、源 SHA-256、目标 Static 字节 SHA-256 和只读 `device_ids` 映射。映射只在内存保存 V1 UUID 与原整数设备 ID，默认对象展示隐藏 UUID。`device_id_for_uuid` 要求再次传入源局点，拒绝跨站或未知 UUID。名称和 IP 不参与身份匹配，映射不得写入产品存储或持久化报告。

该对账不证明历史地址、采样角色或正式 History 写入资格。历史接入仍需每条采样的旧局点、设备 UUID、原始目标及可核查角色证据，并完成正式 source/generation 和绑定登记。不得从当前 Static 地址反推历史角色，不得将车辆位置类字段当作 PRIMARY/BACKUP。

### V1 Ground WMESH 逐站对账

在离线工具中调用 `reconcile_v1_ground_wmesh`，传入显式源站 Ground 索引、批准的源设备库摘要和目标 Static 快照。工具只读所选 V1 开发局点或 Workspace 隔离测试根内同布局的索引及同站设备库。它核对原始报文、接收时间、旧设备身份与目标 Static，并逐条返回缺失证据。`counts()` 仅输出分项计数。同一条记录可有多项缺失。

读取 Ground 索引和 Raw 前，先检查索引的单局点路径与请求时间窗，再核对同站设备库的批准摘要和目标 Static 快照的精确等价性。任一项不符都停止，不打开 Ground 索引或 Raw。

受控预览调用同模块的 `preview_v1_ground_wmesh`，额外传入 `received_window=(from, before)`，范围为原始接收时间 `[from, before)`。两个端点都必须带时区且窗口最长 31 天。它使用已存在的局点接收时间索引定位候选，在读取任何 Raw 文件之前按原始时间戳精确比较。缺索引、无法索引的接收时间或超出行数及字节预算时，预览拒绝。只打开至少有一条符合范围且通过局点、运行和 Raw 引用校验的记录所引用的 Raw 文件；原始文件校验仍需读取整个被引用的封段。预览只返回匿名计数和未能证明的历史角色、V2 来源与代次及正式导入收据。它不查询设备报文事件时间，也不更改原事件时钟字段。

在仓库根使用项目 Python 并设置 `PYTHONPATH=src`，即可调用同一个预览。以下命令使用隔离运行目录中的合成证据路径：

```text
python -m scripts.storage.reconcile_v1_ground_wmesh "<绝对索引路径>" --source-site "<V1局点ID>" --target-site <V2整数ID> --display-name "<局点名称>" --source-sha256 <批准的设备库SHA256> --target-snapshot "<隔离运行内Static快照绝对路径>" --received-from "2026-12-22T04:00:00Z" --received-before "2026-12-22T04:01:00Z"
```

若批准转换使用了 `--include-fit-aps`，预览也须显式传入该选项。运行前确认源局点读取已获授权并停止源写入。目标快照须为 Workspace `_runs/<task>/<run>/` 中的既有文件。成功时标准输出只有匿名 JSON，失败以退出码 2 返回并且不输出部分报告。

旧设备 UUID 和整数 ID 一致只证明目录对照一致。历史发送身份未确认、地址缺证和无线字段部分解析均保留对应原因。即使当前地址恰好唯一匹配，也不能据此确定历史主备角色。该工具无产品写入、任务登记或回放授权，不生成原生采集收据。

通过逐站核验的原始报文可供隔离先导验证。`v2_legacy_wmesh_history` 的写入入口只接受持有停止租约的 Workspace TEST 目标、独立批准的单段收据摘要和已登记的 Raw 文件身份。原文与接收时间冷读对账后使用既有 `syslog_facts`，来源为 `LEGACY_WMESH_CONVERSION`，归属为 `UNMAPPED`。先导不写任务、设备目录或当前事实，不授权正式数据写入。证据不全的 Raw 对保留，复跑不会清空或覆盖它。

已登记产品的未关联来源 IP 回放只读取当前受保护 CONTROL 下固定的 `legacy-wmesh-site-<site-id>-run-<run-id>.proof`。该证明由独立批准方提供，必须绑定 CONTROL、目标 DATA 根、History、Raw 目录、原文与收据的文件身份和批准的收据摘要。查询在同一局点核验原始段和已提交事实，页面与剪贴板标记「V1 历史转换」。证明缺失、错误或不同局点的迁移段不能回放。映射查询、任务索引和整站副本保持原契约。产品回放入口只读，未启用正式数据批量迁移。

## V1 交换机观测回放

`query_v1_switch_observations.py` 复用设备 Static 转换的精确 UUID 对账结果，按目标交换机整数 ID 分页查询 V1 LLDP 或交换机光衰。依赖主线 `convert_v1_device_static.py` 与 `quiescent_sqlite`，只接受获准的真实开发库或隔离运行目录。

- 命令行需显式指定源局点、目标局点、目标 Static 快照、已核准的源 SHA-256、设备整数 ID 和查询流。目标快照只能来自 Workspace 隔离运行目录。
- 四种查询流为 `lldp-current`、`lldp-history`、`optical-current`、`optical-history`，每页最多 40 条，使用 `--after-id` 接续。源文件摘要变化须重新对账。
- 仅返回设备 UUID 和行内局点都准确匹配的记录，局点缺失或冲突计入 `scope_unconfirmed_rows`。不按名称、管理 IP、MAC 或接口名称关联设备，也不推断 AP 设计归属。
- `legacy_snapshot` 与 `legacy_retained_change` 分开返回。`missing` 保留原意，不能解释为 AP 离线。时间保持源文本，不猜时区或重建事件。
- `raw_reference_present` 仅说明源行有 Raw 引用，不证明文件存在或原文有效。查询不打开该引用，不暴露原始路径、UUID、凭据或整行 JSON。
- 该入口只提供离线只读查询，尚未接入产品 GUI，不写入 V2 Current、History 或 Events，不授予采集成功或正式事件导入权限。

`read_switch_raw_page` 是显式调用的离线原始字节读取接口。只接受源记录内完全匹配的局点相对路径 `files/config_center/raw_logs/collect/<collect_run_uuid>/<device_uuid>.log`，不跟随旧机器绝对路径、不按路径后缀重定位、不读取 Production。设备和局点沿用同一 Static 对账，批次与设备文件名须逐字匹配。

- 单文件最多 1 MiB，每页最多 16 KiB，保留原始字节和换行，不尝试解码或补造内容。返回内容可能包含设备敏感配置，调用方不得自动打印、写入报告或暴露给未授权页面。CLI 默认仅查询观测元数据，不调用原文字节接口。
- 返回当前读取文件的 SHA-256，续页必须回传首读摘要，文件变化即拒绝继续。Windows 持有目录和文件只读 pin，拒绝活动写入、硬链接和重解析路径，读取前后检查文件身份和元数据。其他平台要求调用方先停止写入，并核对读取期间元数据稳定。
- V1 表没有历史 Raw 哈希，现读指纹无法证明源观测当时使用的原文，也不能验证结构化值与原文解析结果相等。`historical_raw_provenance_verified`、`native_raw_verified` 和 `event_importable` 始终为 false。缺文件、无引用、错误批次、越界或超限均拒绝读取，保持未知。
- 只保证所选单库的静止读取及单个原文文件的读取期间一致性，不提供跨库或历史时点一致性。

## 探测历史的只读采用预检

较早的 Heartbeat FleetPing 存档可以明确选择 `HEARTBEAT_LEGACY_UNVERSIONED`。此 profile 仅接受旧写入器的 34 个原始字段，沿用独立审核的局点、运行和整段字节校验。缺少历史主备声明的旧记录只进入原文分页，设备、地址和探测状态不投影，不写入原生 History。损坏的版本化记录不回退到旧 profile。同时验证有代次和无代次的旧样本坐标。无代次格式的零序号保留原值，不用坐标中的正整数替换。坐标时间必须匹配原始时间或其无偏移的毫秒文字。重复样本坐标拒绝整段。诊断只给出首次出现与冲突的原文行号，区分原始字节相同和不同，不输出坐标内容或原文。

一次性转换可调用 `scripts.storage.verify_v1_ping_history.verify_segment`。传入独立审核的原段类型、旧局点、旧运行 ID、解码后 SHA-256、总字节数和记录数，并传入 `reconcile_device_identities` 的内存结果和同一份 V2 Static 导出。工具验证整个原段，逐条保留原字节、偏移、序号和时间。只有原时钟带明确偏移时才生成 UTC。同设备 UUID、原 IP 和原主备声明全部精确匹配时才返回设备和地址 ID。无法绑定的记录只保留原文和原因。汇总不输出设备 UUID 或地址。

输出供后续显式历史回放核验。现有 Quick Ping 正式事实要求真实 Task、Session、完成证明及序号 0～2，不接收旧长批次。不得拆分旧批次以伪造任务。Heartbeat 车端位置字段不代表管理地址角色。此工具无数据库读取或写入、无网络采集，不注册来源，也不发布历史接口。

## V1 MR Raw 逐站对账

离线入口 `reconcile_v1_mr_raw(catalog, source_site=...)` 接受显式源站的 `files/rail_transit/mr_raw_mesh/catalog.sqlite`。源仅限开发 Authority 或 Workspace `_runs` 下的隔离测试站，运行前须停止源写入。工具逐项查询目录索引并核对 MR 相对 Raw 路径两种摘要。缺少目录库时单独报告，无目录索引的文件不在此入口范围。

优先核对 `<safe_folder_name>/raw/<stored_filename>`，仅在该路径缺失时读取同 MR 的 `mesh.sqlite`，用 `source_files.id` 和 `mr_id` 精确查找。存档名称和两种摘要必须与目录库一致，`raw_relative_path` 必须完整等于由旧记录 `log_date` 和存档名称限定的 `raw/YYYY/MM/<stored_filename>`。候选文件大小必须一致。工具不扫描目录，不使用原始文件名、绝对存档路径或相邻局点替补。

原始与解压内容摘要、重复内容、历史解析状态、Raw 可读性以及日志内时间分别保留。日志时间为未指定时区的墙上时钟。日志内未找到时间时保持未知，归档日期和文件时间不用于补齐。工具不创建任务、业务事实、索引或 V2 导入收据。定向测试为 `tests/test_v1_mr_raw_reconciliation.py`。
