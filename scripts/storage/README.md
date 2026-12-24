# 存储审计与迁移脚本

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
