# NetConsole V2 原生 Product 运行规范

> 文档基线：`6fb4573550b1018b5412bf5adad690f8f2b38f1a`（2026-12-31）
>
> 本文只描述正式 `Product` surface。源码中的旧 Web/开发诊断/离线迁移资产
> 可以继续存在，但不得据此推断它们属于正式 V2 运行时。

## 1. 正式入口与边界

正式桌面入口是 `apps/desktop_electron/src/main/entry.ts` 的 `product` 分支，调用
`src/main/v2-product-entry.ts`，再调用 `startSelectedPersistentCatalog(..., 'product')`。
局点确认后，`scripts/persistent-catalog-launch.mjs` 以受管的
`--v2-product-child` 启动 Backend：

```text
Electron product entry
  -> startSelectedPersistentCatalog(surface="product")
  -> --v2-product-child
  -> v2_product_entrypoint.py
  -> v2_persistent_product_child.py
  -> V2 persistent Catalog / Product owners / four stores
```

打包构建由 `scripts/build/build_config.py:backend_entry_file()` 选择
`src/netconsole/backend/v2_product_entrypoint.py`。`scripts/build/clean_build_spec.py`
中的 `V2_RETIRED_BACKEND_MODULES` 是冻结产物门禁；`V2_REQUIRED_BACKEND_MODULES`
中的 `online_mr_parser`、`job_events`、`process_budget` 和
`windows_process_tree` 是合法的 V2 共享模块，不能按目录名删除。

`netconsole.backend.electron_runtime`、`netconsole.backend.api`、旧 Launcher、旧
Ground service 和旧 Job Center application service 仍可能被开发诊断、兼容测试或
离线工具引用。它们不是上述 Product child 的入口；任何后续清理必须先迁移这些
非 Product 消费者，并重新运行冻结产物门禁。

## 2. 四库与证据分层

正式 Catalog 在 `src/netconsole/repositories/v2_persistent_catalog.py` 中固定四个
domain，并按局点目录打开四个独立 SQLite 文件：

| domain | 文件 | 正式职责 |
| --- | --- | --- |
| `static` | `static.sqlite3` | 局点、组织、设备、管理地址、AC/FIT-AP、端口、位置和显式身份关系 |
| `dynamic` | `dynamic.sqlite3` | 有边界的当前事实和当前状态 |
| `tasks` | `tasks.sqlite3` | 任务、采集会话、执行状态及任务证据索引 |
| `history` | `history.sqlite3` | 历史事实和紧凑查询索引 |

四库中的正式业务外键使用正的 SQLite `INTEGER`。`Raw`、`Facts`、`Derived`、
`Archive` 是证据/文件生命周期分层，不是可以互相替换的第五个“库”。解析失败
不能抹除已经确认的 Raw；Raw 存在也不能单独推导任务成功。

局点读取必须固定 `site_id`、启动绑定和四库身份；切换局点时旧请求不得继续
写入或污染新局点。`site_meta` 中的 domain、site_id 和 schema 由
`PersistentIntegerSite`/`_ReadOnlySite` 校验。

## 3. 身份规则

V2 原生身份实现位于 `src/netconsole/core/v2_integer_identity.py`、
`v2_identity_contract.py` 和 `repositories/v2_integer_foundation.py`：

- 局点、设备、地址、来源、代次、任务和会话使用正整数身份；JSON 对超过
  JavaScript 安全整数范围的值使用规范十进制字符串。
- 名称、IP、本地编号和 UUID 不能自动合并两个设备。
- 历史协议字段或离线转换工具中出现的旧 UUID 只是历史/迁移语义；不能把它们
  重新变成 Product 的主键，也不能让 Product 连接 V1 数据库。
- 设备地址是可变的时间关系。地址变化、主备角色变化和设备替换分别记录
  successor/period/replacement 证据，不能覆盖旧历史。

## 4. FIT-AP 业务规则

FIT-AP 管理地址采用 DHCP/动态 IP 业务模型：IP 是当前 AC 观测到的管理地址，
不是设备或物理点位的身份。`v2_persistent_fit_ap_discovery.py` 在登记时要求
`ap_ip` 与同一份 AC 原始观测匹配，这是证据范围校验，不是固定 IP 或“必须与
旧设备使用同一个 IP”的规则。

设备更换时必须显式确认旧设备、旧地址、旧 MAC/序列号和本次 AC 观测，并通过
`device_replacements` 建立旧设备 → 新设备关系。新设备继承的是已确认的物理
位置/位置名称（由 `fit_ap_point_metadata`、区间/站点关联和设备显示资料表达），
不继承旧设备的整数身份、历史 Raw、旧 MAC/序列号，也不以同址同 IP 作为放行
条件。地址可以按当前 DHCP 观测重新登记；历史地址保持可追溯。

光衰、AC 资源和 FIT-AP 登记必须沿 V2 Product 的原生 owner、Tasks、Raw、Facts、
Current、History 链路执行。本文不授权从旧 V1 Service/Repository 读取数据。

## 5. 采集与特殊入口边界

有限采集 owner 通过 `src/netconsole/backend/v2_persistent_collection_admission.py`
进入共享 `CollectionScheduler`，并使用同一局点资源探针、Raw 预算和取消/排空
生命周期。业务 owner 不得另建 Scheduler、SSH 预算或隐藏进程树。

Syslog/WMESH listener 是受管的独立 ingress：TCP/UDP socket 各自有边界和生命周期，
消息进入同一局点受管入口后再写 Raw/Facts。它不是第二个有限设备 Scheduler，
但必须在启动、停止、背压、部分失败和恢复回执中保持可见。

## 6. 文档事实源与验证命令

本规范的事实源顺序是：Product 入口和构建配置 → 四库/身份/owner 源码 → 定向
测试与架构 Guard → Windows/现场证据。阶段报告或 V1 文档不能覆盖当前源码。

业务专题的 V2 原生入口如下；专题文档中的历史基线只表示当时的证据，不改变本
文档绑定的当前源码基线：

| 领域 | V2 规范/证据入口 | 当前实现锚点 |
| --- | --- | --- |
| AC / FIT-AP | [`C09-fit-ap-direct-capture`](netconsole-v2/C09-fit-ap-direct-capture.md) | `v2_persistent_fit_ap_discovery.py`、`v2_persistent_fit_ap_resources.py`、`v2_product_fit_ap_optical_approval.py` |
| 交换机 / LLDP | [`D16-trackside-switch-admission`](netconsole-v2/D16-trackside-switch-admission.md) | `v2_persistent_catalog.py` 中的 switch/LLDP owner 与 `v2_persistent_collection_admission.py` |
| MESH / MR | [`C07-mr-switch-history`](netconsole-v2/C07-mr-switch-history.md)、[`D13-mesh-physical-ap-scope`](netconsole-v2/D13-mesh-physical-ap-scope.md) | `services/online_mr/`、`core/mr_collect/parser/`、persistent MESH/MR routes |
| Syslog / WMESH | [`D23-syslog-ingress-budget`](netconsole-v2/D23-syslog-ingress-budget.md)、[`E06-syslog-ingest-profile`](netconsole-v2/E06-syslog-ingest-profile.md) | `v2_product_runtime_syslog.py`、native Syslog prepare/projection 与受管 listener |
| Ground / 无人值守 | [`D04-ground-history-syslog`](netconsole-v2/D04-ground-history-syslog.md)、[`D10-ground-restart-admission`](netconsole-v2/D10-ground-restart-admission.md) | V2 persistent Ground routes、Tasks/Raw/History 绑定 |
| Windows 交付 | [`BUILD_AND_RELEASE`](../release/BUILD_AND_RELEASE.md)、[`WINDOWS_SERVER_TEST_CHECKLIST`](../release/WINDOWS_SERVER_TEST_CHECKLIST.md) | `v2_product_entrypoint.py`、`v2_persistent_product_child.py`、Electron Product build |

在仓库根目录执行：

```bash
python -m scripts.check_workspace_layout
python -m scripts.architecture.check_runtime_paths
python -m scripts.architecture.check_product_architecture
python -m compileall -q src/netconsole
```

上述命令只证明 Linux 源码/架构门禁；Electron 原生窗口、冻结包、安装升级、
Windows 进程树和真实设备仍必须由 Windows 验收提供独立证据。

