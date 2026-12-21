# NC-V2-CODE-SIZE-AUDIT-001 — 代码规模与精简审计

基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`。测量方法：`git ls-files` 工作树枚举计数（本审计口径），与研发治理口径（E03/PC-23）交叉对照。

## 一、规模基线（本审计实测）

| 范围 | 文件数 | 行数 |
|---|---|---|
| Python 生产（`src/netconsole/`） | 895 | 394,071 |
| Python 测试（`tests/`） | — | 324,763 |
| Renderer 非测试（`apps/desktop_renderer`） | — | 约 106,708 |
| scripts | — | 67,215 |
| Electron 生产（`apps/desktop_electron/src`） | — | 约 19,670 |
| 生产相关合计（Python+Renderer+Electron） | — | 约 587,000 |
| 文档 `docs/` | 约 1,748 文件 | 其中 `architecture/netconsole-v2/` 114 文件 |

相对 `main` 的差异（`git diff` 工作树口径）：变更 776 文件，**新增 531、修改 245、删除 0**，净增 118,059 行、删除 3,764 行。V2 子系统（`v2_*`/`integer` 相关生产文件）108 文件 24,294 行，其中 28 个模块 docstring 明示 TEST/isolated 限定。

最大单文件：`ground_unattended_repository.py` 6,948 行、`mesh_analysis_query_service.py` 6,795 行、`database.py` 5,829 行、`application_service.py` 5,778 行、`trackside_ap_business.py` 5,174 行、`MeshAnalysisView.vue` 5,303 行、`syslog_runtime.py` 4,492 行、`supervisor.py` 4,010 行、`h3c_ac_collect_service.py` 3,740 行。

## 二、与研发治理口径对照

研发矩阵 PC-23（E03 同口径）记录：原 475,710 行，净增 24,180，目标 237,855，仍差 262,035；`392907de` 时点 499,890 行（1,296 文件），较 `0a3253fe` 增 487 行，并注明「减半与 100× 不是首包门槛」。本审计口径（Python 生产 + Renderer ≈ 500,779 行量级）与 499,890 行同一量级，差异来自统计时点与是否含 scripts/Electron，不构成矛盾。两口径共识：**当前分支是纯叠加增长，无净删除**（NC-AUD-070）。

## 三、重复实现清单（NC-AUD-071，P2/E1）

| 职责 | 并存实现 | 后果实例 |
|---|---|---|
| 任务列表 | `TaskRepository.list_filtered` × `JobCenterQueryService.list_tasks` | 新路径已修、旧路径仍慢（NC-AUD-022） |
| 设备/会话身份 | B01 UUID 契约 × 整数 foundation | 双键并行（NC-AUD-002） |
| 轻量包/静态交换 | integer pack（name-only）× `lightweight_site_database`+`site_sync` × TEST 静态快照 | 语义三分（NC-AUD-050） |
| 结果解码校验 | `task_repository` 内 decode/verify × `query_service` 一份 | 修复只落一侧 |
| V2 存储 | shadow × integer foundation × persistent catalog 三套四域 | 准入语义互斥（NC-AUD-012） |
| 任务运行时 | JobCenter `TaskRuntime` × 整数所有者单槽位 | 生命周期分叉（NC-AUD-019） |
| History 存储 | `history_events` × `history_events_v2` × `ground_unattended_events` 三代 | 同一事实多代重复（专项 G） |

## 四、精简分类 S1–S5（NC-AUD-072，P2/E1）

| 类 | 定义 | 候选与量级 | 前置条件 |
|---|---|---|---|
| S1 | 可直接合并/删除 | 仅测试引用的生产模块（`v2_identity_mapping` 153 行、`v2_integer_watermark`、`v2_migration_preview`、`v2_integer_restore_preflight`、`rc_storage_admission`，NC-AUD-008）；重复 decode/verify 实现；已删无效里程包装（先例 −4 行）→ 量级数千行 | 引用图复核 + 动态导入登记 |
| S2 | 业务接管后分域删除 | 旧 supervisor/syslog/quick_ping 正式链、旧任务列表、旧 LLDP/MeshLink 路径、归档旧链 → 占可精简总量大头（与「减半」目标的 262,035 行差额同量级） | 每域 L4 验收通过后同变更删除并留差异报告 |
| S3 | 需架构重构 | 巨型模块拆分（NC-AUD-007）、双运行时统一（NC-AUD-019）、双身份收敛（NC-AUD-002）、三代 History 合一（NC-AUD-041） | 测试护栏前置，禁无护栏大爆炸重构 |
| S4 | 高兼容风险，勿动 | 历史格式读取器（`history_events/_v2` 兼容读）、导出契约、回滚格式只读目录（PC-29 底座）、旧轻量包读取兼容 | 仅在数据迁移对账完成后评估 |
| S5 | 必须保留 | 协议分帧（octet-counting/行模式）、Raw 证据落盘与回执、D11/D12 的间隔/分母/UNKNOWN-GAP 领域语义、安全准入（NTFS 钉扎、回执） | — |

## 五、结论

「生产代码减少 50%」在 V1 完整保留、V2 叠加建设的前提下数学上不成立（NC-AUD-070）：当前唯一诚实的精简路径是**随接管删旧链**（S2 为主、S1 先行、S3 提供结构），以净生产行数（排除生成代码/第三方）分里程碑验收。任何在 G2 完成前以行数论证交付的表述都应被驳回；任何无接管证据的先行删除都等于删正式产品功能。建议基线表入仓可复算（脚本输出文件数/行数/分类），RC1 报告只引用该基线。
