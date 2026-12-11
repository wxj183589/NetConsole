# 三域重构任务清单

产品 v1.5.23，审计基线 3d09057f。按用户要求沿用当前分支。PR 136 已合并至 fcef4f85。地面存储提交已有独立历史。下表的测试为各节点验收标准。

| ID | 阶段与修改范围 | 依赖及输入 | 输出及测试 | 状态与缺口 |
| --- | --- | --- | --- | --- |
| T00–02 | 只读盘点与领域建模 | 真实局点库、Renderer、Repository | 物理表映射与归属表 | PARTIAL，已盘点设备库，其他业务库和附件待核 |
| T03 | AP 基线 | 现有回放和设计库 | 身份、光衰、设计回归 | PARTIAL，42 项通过，完整采集回放待对账 |
| T10 | 无线 UI | AP 基线、AC 路由 | AC 运行能力和两侧收光 | PASS，运行表与前端请求已收口 |
| T11 | 设备档案 UI | 字段清单 | 移除工程字段，保留基本维护 | PASS，基本资料及完整技术档案已验证 |
| T12–13 | 组织结构与 UI 验收 | 三个页面 | 设备及区间视图，双尺寸 Electron | PARTIAL，组件及双窗口读取通过，演示站已进入区间视图，真实业务闭环待验 |
| T20–24 | 后端、DTO、服务、解析 | T13 | 三域契约和回放对比 | PARTIAL，无线查询与资源 XLSX 已分侧输出，轨交工程写入迁移待完成 |
| T30–34 | 隔离重建与历史兼容 | T24、逐局点映射 | 身份、外键、附件、历史对账 | PENDING |
| T40 | 生成业务数据 | T34、源目标差异 | 排除 demo、机器偏好和凭据的清单 | PENDING |
| T41–43 | 生产备份、切换、回滚 | T40、已验证的恢复演练 | 九局点对账及正式入口验证 | BLOCKED，源目标局点和行数不同，尚无已验收数据集 |
| T50–52 | Electron、审计和交接 | T43 | 双分辨率、重启、多局点、远端 SHA | PENDING |

产品提交按本文件 Git 历史和 DevStatus 追溯。生产仅执行只读盘点。

## 2026-12-08 Phase 2–4 实际进度

实现提交 `d155f504`。证据文件位于 Workspace 的 `test-data/NetConsole/domain-evidence-01a2524b`，全量备份和清单位于同级 `production-backup-01a2524b`。以下记录接续上表。

| 工作项 | 依赖 | 状态 | 提交或证据 |
| --- | --- | --- | --- |
| AP 元数据写入、轨交 API | T03、T13 | PASS，编辑和导入进入轨交服务，按 AP UUID 审计 | d155f504，API 与持久任务测试 |
| AP 解析、设计与两侧收光 | T03 | PARTIAL，定向回归通过，详情和版本操作待实机闭环 | AP_PIPELINE_COMPATIBILITY.md |
| 三域服务解耦 | 轨交 API | PARTIAL，设备 station/project_phase 和部分同步路径待收口 | DOMAIN_DATA_MODEL.md |
| 轨交新 Schema 与隔离重建 | 生产基线 | PARTIAL，九个设备库达到 v7，其余业务库待验收 | reconciliation.json |
| 生产九局点基线 | 目标根只读盘点 | PASS，完整文件已核验 | verification.json、sha256-manifest.jsonl |
| 开发增量与冲突 | UUID、逐行业务数据 | PARTIAL，已迁入杭州 9 号线设计，设备差异待归因 | design-increment.json、shared-site-row-comparison.json |
| 最终数据目录生成 | 业务库、附件与开发增量闭合 | BLOCKED，附件存在未解析路径 | attachment-classification.json |
| 生产部署 | 最终目录通过验收 | BLOCKED | DATA_MIGRATION_FINAL_REPORT.md |
| 回滚验证 | 完整备份 | PARTIAL，九设备库隔离恢复通过，完整应用切换演练待执行 | backup-restore-devices.json |
| Electron | 设备候选库 | PARTIAL，双尺寸四页面读取通过 | electron.json |

## 2026-12-08 九局点 staging 复核

| 工作项 | 依赖 | 当前状态 | 证据 |
| --- | --- | --- | --- |
| 设备工程写入与现场回传 | 轨交 v8 | 设备工程归属有独立事务写入和审计。旧现场包的 AP 工程更新、冲突处理和重放已有回归 | test_device_repository.py、test_site_storage.py |
| 九局点隔离重建 | 已验证生产备份 | PASS，698 个设备 UUID 均有工程归属行，外键及完整性通过 | staging-devices-reconciliation.json |
| 开发附件 | 局点 UUID、采集批次和完整路径 | PASS，补齐 5,323 个文件。347 条缺失引用按用户决定保留 | verified-development-attachments.json、attachment-classification.json |
| 安装态写入与生产切换 | 新旧程序一致读取工程变更 | BLOCKED，既有安装程序的写入无法被轨交权威读取 | installed-writer-compatibility.json |
| 完整应用回滚及目标根验收 | 可兼容工作的生产程序 | PARTIAL，657 个 SQLite 文件已还原核验，生产未切换 | backup-restore-sqlite.jsonl |

实现提交 8d150728、61f1e1bc。设备 API 与分类定向测试 123 项、旧导入 37 项、Renderer 61 项通过，TypeScript、Renderer Build、Ruff 和 Python 编译通过。隔离演练完成实际目录切换及回滚。切换后的 50,006 个文件和回滚后的 45,174 个文件逐一校验通过，原 16,294 个子目录恢复。证据为 rollback-drill-switched-verify.json 和 rollback-drill-restored-verify.json。

## 2026-12-08 共享运行态与内网基线

| 工作项 | 状态 | 依赖和证据 |
| --- | --- | --- |
| AC 详情缓存、Mesh-Link 局点身份、跨进程查询 | PARTIAL | bcc34437、f96a4a0d、9a05ea7c、35dbd790；专项验收见 SHARED_RUNTIME_CACHE_ACCEPTANCE.md |
| 光衰事务提交后缓存及失败保值 | PARTIAL | f5e732ad、0f3e0cb9，独立双侧和回滚定向测试通过 |
| hzl10 内网设备身份与生产增量 | PARTIAL | 用户已确定内网权威。9 个生产 AP 和 4,715 条历史已入隔离库，剩余字段级对账见 DATA_MIGRATION_FINAL_REPORT.md |
| 最终 Electron 和生产受控切换 | BLOCKED | 最新候选的展示、重启及九局点最终清单仍在核验 |

## 2026-12-08 最新候选复核

九局点主库与 hzl10 字段级增量对账已完成，生产切换受旧程序写入隔离门禁阻挡。最新验收和来源清单详见 DATA_MIGRATION_FINAL_REPORT.md。

## 1.5.24 源码验收与发布依赖（2026-12-08）

| 工作项 | 状态 | 提交与证据 |
| --- | --- | --- |
| 三域界面与双尺寸导航 | PASS | 004d5d0d、010c835e、6d71b99a。真实窗口 1920×1080、2560×1440 各 7 张截图，证据 native-1920.json、native-2560.json；Renderer build 通过。 |
| 设计草稿写入后重启读回 | BLOCKED | native-design-edit.json。只读回放返回 BASE_DATA_WRITE_DISABLED，重启保留原值。隔离副本写入启动命令被自动审批拒绝。 |
| 九局点旧候选数据对账 | PASS | 3482baa4、786dc705。867 张共有表逐行指纹一致，42,692 个业务附件复算通过，347 个缺件引用按原决定登记。 |
| 新版空库重建工具 | PARTIAL | e4b61971，8 项定向测试通过；正式数据重建依赖发行版 Schema、备份和恢复门禁。 |
| AP 身份、光衰与正式发布 | PARTIAL | 0b944529。缓存热查询已实测。旧 AP 光衰投影会优先取邻端 RX，交换机旧读数的 API 时间仍来自 AP。正式采集、升版、打包、安装与切换待验。 |

## 2026-12-08 发布门禁复查

| 工作项 | 状态 | 本轮证据 |
| --- | --- | --- |
| 杭州 9、10 号线设备恢复 | PASS（隔离数据库） | DOMAIN_REFACTOR_ACCEPTANCE.md 逐站清单。117 和 76 个 UUID 全部保留。fc095a34 修复无线摘要读取退役字段。 |
| 双端收光及宁波历史 | PASS（定向回放） | 6acfefb6、589b7305、a25be6be。正常仓储读回宁波 1 号线 4122 条、6 号线 1826 条双侧历史。现场采集另验。 |
| AP 草稿真实写入及重启 | PASS（隔离 Electron） | 原生 UI 保存新草稿，重开进程后 SQLite 与页面读回同一草稿。已恢复旧说明并再次保存。 |
| 多进程共享 AP 索引 | PASS（本机回环负载） | e5324502、c57e6e11。四个独立客户端的 8192 次单键请求全部命中，共 16 次版本检查 SELECT、0 写入。详见 DATABASE_QUERY_PERFORMANCE.md。 |
| 无人值守与实验设备 | PARTIAL | ca23b802。UDP 实收并完成重启恢复，AC 三链路为模拟输入。捆绑 fping 产品入口对本机 24/24 次探测成功。 |
| 杭德布点原件 | PARTIAL | XLSX SHA-256 3b2d98a1dcf2fb964f80275d66eabf9c8745dbffe5a24a35dac9f6280387eab3。用户的 25 个站名中 24 个可按候选节点名称定位；东山漾站待确认工程别名。源表存在分期汇总差异，保存原件与逐项预览。 |
| 正式打包、卸装与数据根重建 | BLOCKED | 依赖采集、完整新库和客户端验收。GitHub 显示产品 PR #136 已于北京时间 2026-12-08 02:56 合并。 |

## 2026-12-08 九个新主库与 HCL 复核

| 工作项 | 状态 | 依赖与证据 |
| --- | --- | --- |
| 新 Schema 隔离重建 | PASS（九个主库） | a867734a。以 production_safe 重开后逐表指纹一致，九库完整性正常、外键违规 0，48 项定向测试通过。完整目录组装另验。 |
| 采集、停止与双侧光衰 | PARTIAL | 模拟器 AC 成功解析两台 FIT-AP，交换机读到 55 个 RX 和两个 LLDP 邻居。FleetPing 停止后零 worker。AP 直连认证与可达性待解决。详见 UNATTENDED_1_5_24_LOCAL_ACCEPTANCE.md。 |
| Renderer 编译及构建 | PASS | apps/desktop_renderer 的 pnpm build 完成 vue-tsc 与 Vite 构建。构建报告含 CSS highlight 和分块体积警告。 |

## 2026-12-08 光衰历史事务回归

AcRepository.replace_fit_ap_optical 对成功采样在同一个 SQLite 事务更新端点光衰最新值及历史事实。新旧值相同时仍记录采集样本，保留原始时间。端点侧别仍分别提交；失败结果不覆盖有效测量。历史表的本轮代码已移除自动十条裁剪。定向验证在 1,000 次重复读数和 11 次值变化后分别保留 1,000 条 sample 与 11 条 change。test_optical_retention.py、test_fit_ap_optical_partial_success.py 共 10 项通过，Ruff 通过。

本轮补齐交换机侧光衰历史：首次成功采样和后续每次端点采样均在设备事实事务内追加历史，重复读数记 sample，变化记 change，移除交换机光衰 Recent10 清理。历史分页计数不再把 10 当作总数上限，LLDP 仍保持原有 Recent10 策略。`test_device_fact_repository.py`、`test_engineering_recent10_retention.py`、`test_optical_retention.py`、`test_fit_ap_optical_partial_success.py` 共 43 项通过。`test_ac_management.py -k fit_ap_optical` 18 项通过，Ruff 和 Python 编译通过。真实交换机端点入库读回仍未验证。

## 2026-12-08 最终光衰快照与交换机采集闭环

以下结果覆盖本文件较早记录的“每次成功采样追加光衰历史”策略。旧 AP/交换机光衰历史保留，但新采集只更新每端点的 current/previous 快照；相同读数只更新时间，变化滚动上一状态，失败保留有效读数。交换机身份使用稳定设备 UUID + 规范化物理接口。

| 工作项 | 状态 | 本轮证据 |
| --- | --- | --- |
| HCL 交换机真实光衰采集、SQLite 写入和独立进程读回 | PASS（隔离库） | S6850 真实只读 CLI 55 个有效 RX；隔离库重开后 55/55 端点的 RX、TX、接口和采集时间一致。SQLite integrity `ok`、外键违规 0、重复端点 0。证据 `test-data/NetConsole/v124-synthetic-design/hcl-switch-optical-write.json` 与 `hcl-switch-optical-restart-readback.json`。 |
| 光衰双快照、重复值、变化、失败保值、乱序及 AP/SWITCH 隔离 | PASS（定向 SQLite 测试） | `tests/test_optical_retention.py`、`tests/test_device_fact_repository.py`。 |
| LLDP 保留最后邻居、完整采集确认消失、重复消失抑制、恢复和再消失 | PASS（定向 SQLite 测试） | `test_complete_lldp_snapshot_records_missing_and_recovery_without_erasing_last_neighbor`；当前 LLDP Electron 故障处理闭环未验收。 |
| 当前分支其他采集协议兼容 | PARTIAL | HCL 覆盖单台 S6850 和模拟 AC；不同设备型号、Comware V5 与真实无人值守综合事件仍待验。 |

本轮没有触碰生产数据根、正式数据切换、版本号或发布包。正式部署与 1.5.24 总发布门禁仍按其独立清单保持未完成状态。

## 2026-12-08 LLDP、兼容性与归档阶段

| 项目 | 依赖 | 本轮状态及证据 |
| --- | --- | --- |
| LLDP 故障闭环和重启 | 双快照、独立设备库、详情 API | PASS（隔离数据）。真实 Electron 两个视口 1920×1080、2560×1440 均覆盖发现、改名、消失、处理、恢复、关闭和再发。关闭隔离启动器后重新启动，两个事件和四条人工记录可读。14 张截图及索引见 Workspace `test-data/NetConsole/lldp-electron-20261208/playwright-report.json`。设置页立即重启在测试模式下未完成重启，该入口单独为 NOT VERIFIED。 |
| 身份冲突和当前接入投影 | 稳定 UUID、带类型 Chassis ID、MAC/SN、完整采集范围 | SQLite 定向回归覆盖身份切换、冲突保留、同一机箱多远端口、局点内当前物理关系。缺少明确总数的 H3C 响应保持最后邻居；该输出格式下自动识别消失仍待设备验证。 |
| 采集兼容性 | 基线 Golden、独立 HCL 实验 | PARTIAL，见 COLLECTION_REGRESSION_REPORT.md 与 DEVICE_PARSER_COMPATIBILITY.md。 |
| 实时归档 | 原始证据与局点索引 | 隔离 PoC 9 项通过。现场写入器接入及设备故障后的磁盘耐久性待验，见 RAW_EVIDENCE_ARCHIVE_POC.md。 |
| 杭州 9、10 号线最终恢复及发布 | 上述采集门禁 | 待验。本阶段使用隔离库，正式数据修改 0，数据库删除 0。 |

以上任务对应本节所在的产品提交，完整 SHA 登记于 DevStatus。

## 2026-12-08 发布准备复核

本轮从产品 f9ccc441、DevStatus 40e1cff8 开始。每项代码与证据可从本节所在提交及 DevStatus 产品提交号追溯。

| 门禁 | 状态 | 范围、依赖及证据 |
| --- | --- | --- |
| A · AC 契约及硬件替换 | PASS | 完整 AC 模块 232 项通过，与光衰及设计组合 250 项通过。迟到观测、独立交换机采集时间、旧硬件关联保留见 COLLECTION_REGRESSION_REPORT.md。 |
| B · LLDP 身份、消失及重启 | PASS（已验范围） | 成对命令边界、可解析的全局列表与计数共同限定消失判断。真实双尺寸设置页重启后身份查询恢复。协议验证按样本和型号见 DEVICE_PARSER_COMPATIBILITY.md。 |
| B · 全部目标型号及现场运行 | PARTIAL | 定向协议和无人值守 253 项通过。Comware V5、多型号现场 SNMP、主备切换和连续运行缺少现场证据。 |
| C · 归档 | PASS（隔离 PoC），现场稳定性 NOT VERIFIED | 19 项定向测试，Zstd 与 Deflate 分别压测 80,000 条。进程强杀、SQLite 满盘、发布与索引之间中断及恢复见 RAW_EVIDENCE_ARCHIVE_POC.md。实体卷耗尽、断电和产品运行时接入待验。 |
| D · 杭 9 设备与关系 | PASS（隔离数据） | 已核验备份，117/117 设备 UUID，251/251 LLDP。凭据及源缺值见 HZ9_DEVICE_RESTORE_AUDIT.md。 |
| D · 杭 10 设备与关系 | PASS（隔离数据） | 内网源 76/76 UUID，1,026/1,026 LLDP，939 个原始 AC/AP 关系及 9 个核实的生产增量。见 HZ10_DEVICE_RESTORE_AUDIT.md。 |
| 双侧光衰 | PASS（已核实端点） | 既有 HCL 采集与重开基线见 COLLECTION_REGRESSION_REPORT.md，本轮候选光衰按同侧证据恢复。 |
| P2 · 热路径与索引 | PARTIAL | 两站设备批量读取消除逐台查询；隔离执行计划及现有多进程度量见 DATABASE_FIELD_MINIMIZATION.md、DATABASE_QUERY_PERFORMANCE.md。现场负载待验。 |
| 备份及恢复 | PARTIAL | 既有备份与恢复演练适用原有基线。正式切换窗口的静止、备份及回滚复验待执行。 |
| 新正式根及安装态最终 Electron | NOT VERIFIED | 本阶段仅生成隔离候选。升级、构建、正式重建和安装态验收属于后续阶段。 |

整体 PARTIAL。设备及关系逐项对账见 DEVICE_RELATION_RESTORE_MATRIX.md。PRODUCTION_DATA_MODIFIED=0，DATABASES_REMOVED=0。

## 2026-12-09 杭州两线历史取证

4,469 条旧索引已逐项核对。4,467 份 AC 轮询原始回显离线复算通过，另两条仅有结构化观测。安装态两站指定快照及重启读回 PASS。默认回放排序已在源码修复。现场实时流和车载原始会话仍为 NOT VERIFIED。详见 [逐项审计](../archive/acceptance/2026-12/MR_SESSION_RESTORE_AUDIT.md) 和 [历史回放验收](../release/MR_HISTORY_REPLAY_ACCEPTANCE.md)。

## FIT-AP 资源与双侧光衰工作台

无线工作台、轨旁 AP 工作台与共享浮动详情的实现和未验证项目见 [专项验收](FIT_AP_WORKBENCH_ACCEPTANCE.md)。实采服务、Electron 交互和离线回放分别登记。
