# 存储审计与迁移脚本

本目录保存 SQLite 存储盘点和生命周期分析工具。脚本必须明确数据根、读写模式和回滚边界；不得把 Legacy external HistoryStore 作为迁移或维护对象。

`audit_engineering_state.py` 是只读盘点工具，不得访问或修改 `D:\NetConsoleData`。

## V1 设备与分组一次性转换

`convert_v1_device_static.py` 只读显式指定的单局点 `db/devices.db`，生成现有 schema-3 Static JSON，交由既有批准导入流程创建全新 V2 局点。它不写目标库、不合并现有局点、不恢复凭据，不按名称或 IP 匹配设备。

在仓库根使用项目 Python 并设置 `PYTHONPATH=src`，运行 `python -m scripts.storage.convert_v1_device_static <devices.db> --source-site <V1局点ID> --target-site <新的V2整数ID> --display-name <局点名称>`。默认只输出数量、类型缺口和源摘要。显式增加 `--output <项目Workspace内路径>` 才创建 JSON，已有文件拒绝覆盖。目标 ID 必须由正式导入流程确认可用。

运行前停止源写入。共用 `read_quiescent_sqlite` 入口在 Windows 固定路径与文件句柄并拒绝写入和删除共享。非空 WAL 或 Journal、活动写入者、硬链接、符号链接和 Reparse Point 均拒绝。静止 SHM 仅在 Windows 受保护读取时允许。源及各 sidecar 元数据在读取前后复核，源 SHA-256 在受保护回调内计算。不要复制或清理真实数据根或 sidecar 来满足此前置条件。

源仅允许 `D:/NetConsoleData-dev/sites` 或 Workspace 的 `test-data/NetConsole/_runs` 下的 `db/devices.db`。输出只能放在既有 `_runs/<task>/<run>/` 内，父目录必须已存在，文件以独占创建方式写入。生产根、其他 V1 局点、V2 根及 `D:/study` 均不能作为输出位置。输入和输出都在解析前检查路径祖先，拒绝链接与 Reparse Point。

所有分组的 `site_id` 必须与显式源 ID 一致。存在的 `site_meta.json` 若包含 ID 也必须一致。空分组必须有匹配的元数据 ID，禁止只凭目录名推断。元数据限制为 64 KiB，并检查读取期间变化。

设备保留原整数 ID，UUID 仅在内存验证唯一性。分组保留原 ID，转换为 `other`，统一挂到新增线路根下。V1 分组没有父级或类别字段，脚本不推断车站、车辆段和上下级。`AC/SW/FIT-AP/MR` 有精确类型映射，其余类型进入 `other` 并列入报告。主备地址逐条保留，重复名称或 IP 不合并。AC 关联、端口、轨道区间、车辆、历史和业务状态不在本转换范围。

同一静止源和相同参数生成字节一致的产物。重复执行正式导入必须遵循既有新局点不覆盖规则，不能借转换脚本覆盖或重建已存在的 V2 数据。定向测试为 `tests/test_v1_device_static_conversion.py`。

### 内存设备身份对账

一次性转换工具可调用同模块的 `reconcile_device_identities`。调用者必须已获准读取显式源局点，并提供相同的源路径、源 ID、新目标整数 ID、显示名、原转换报告中的 `expected_source_sha256`，以及从该目标新导出的包含 site profile 的 `target_snapshot`。函数复用受保护源读取，检查源摘要未变化、UUID 唯一，并逐条核对所有转换 Static 记录。源摘要、目标局点或任一记录不同均拒绝。函数不打开或修改目标数据库。

结果 `DeviceIdentityReconciliation` 包含源/目标局点、源 SHA-256、目标 Static 字节 SHA-256 和只读 `device_ids` 映射。映射只在内存保存 V1 UUID 与原整数设备 ID，默认对象展示隐藏 UUID。`device_id_for_uuid` 要求再次传入源局点，拒绝跨站或未知 UUID。名称和 IP 不参与身份匹配，映射不得写入产品存储或持久化报告。

该对账不证明历史地址、采样角色或正式 History 写入资格。历史接入仍需每条采样的旧局点、设备 UUID、原始目标及可核查角色证据，并完成正式 source/generation 和绑定登记。不得从当前 Static 地址反推历史角色，不得将车辆位置类字段当作 PRIMARY/BACKUP。

### V1 Ground WMESH 逐站对账

在离线工具中调用 `reconcile_v1_ground_wmesh`，传入显式源站 Ground 索引、批准的源设备库摘要和目标 Static 快照。工具只读所选 V1 开发局点或 Workspace 隔离测试根内同布局的索引及同站设备库。它核对原始报文、接收时间、旧设备身份与目标 Static，并逐条返回缺失证据。`counts()` 仅输出分项计数。同一条记录可有多项缺失。

旧设备 UUID 和整数 ID 一致只证明目录对照一致。历史发送身份未确认、地址缺证和无线字段部分解析均保留对应原因。即使当前地址恰好唯一匹配，也不能据此确定历史主备角色。该工具无产品写入、任务登记或回放授权，不生成原生采集收据。

通过逐站核验的原始报文可供隔离先导验证。`v2_legacy_wmesh_history` 的写入入口只接受持有停止租约的 Workspace TEST 目标、独立批准的单段收据摘要和已登记的 Raw 文件身份。原文与接收时间冷读对账后使用既有 `syslog_facts`，来源为 `LEGACY_WMESH_CONVERSION`，归属为 `UNMAPPED`。先导不写任务、设备目录或当前事实，不授权正式数据写入。证据不全的 Raw 对保留，复跑不会清空或覆盖它。

已登记产品的未关联来源 IP 回放只读取当前受保护 CONTROL 下固定的 `legacy-wmesh-site-<site-id>-run-<run-id>.proof`。该证明由独立批准方提供，必须绑定 CONTROL、目标 DATA 根、History、Raw 目录、原文与收据的文件身份和批准的收据摘要。查询在同一局点核验原始段和已提交事实，页面与剪贴板标记「V1 历史转换」。证明缺失、错误或不同局点的迁移段不能回放。映射查询、任务索引和整站副本保持原契约。产品回放入口只读，未启用正式数据批量迁移。

### V1 MR Raw 逐站对账

离线入口 `reconcile_v1_mr_raw(catalog, source_site=...)` 接受显式源站的 `files/rail_transit/mr_raw_mesh/catalog.sqlite`。源仅限开发 Authority 或 Workspace `_runs` 下的隔离测试站，运行前须停止源写入。工具逐项查询目录索引并核对 MR 相对 Raw 路径两种摘要。缺少目录库时单独报告，无目录索引的文件不在此入口范围。

优先核对 `<safe_folder_name>/raw/<stored_filename>`，仅在该路径缺失时读取同 MR 的 `mesh.sqlite`，用 `source_files.id` 和 `mr_id` 精确查找。存档名称和两种摘要必须与目录库一致，`raw_relative_path` 必须完整等于由旧记录 `log_date` 和存档名称限定的 `raw/YYYY/MM/<stored_filename>`。候选文件大小必须一致。工具不扫描目录，不使用原始文件名、绝对存档路径或相邻局点替补。

原始与解压内容摘要、重复内容、历史解析状态、Raw 可读性以及日志内时间分别保留。日志时间为未指定时区的墙上时钟。日志内未找到时间时保持未知，归档日期和文件时间不用于补齐。工具不创建任务、业务事实、索引或 V2 导入收据。定向测试为 `tests/test_v1_mr_raw_reconciliation.py`。
