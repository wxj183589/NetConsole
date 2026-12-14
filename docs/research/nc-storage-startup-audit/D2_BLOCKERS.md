# D2.0 阻塞与风险

更新时间：2026-12-12

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-001 | `BLOCKED` | HZL10 备份没有 `files/rail_transit/mr_raw_mesh` 和 `catalog.sqlite` | 旧 MESH V2 页面无法从该 Authority 得到 Catalog/Session | 提供真实旧 MESH 归档，或为 AC Mesh-Link 建独立 Archive Adapter |
| B-002 | `BLOCKED` | 备份没有可识别的车载 MR 归档 Session 目录 | 归档播放、Raw Session 定位无法验收 | 获得授权的真实 Session 备份 |
| B-003 | `NOT RUN` | `rustc/cargo` 不在环境；未安装 | Rust/PyO3/Sidecar 无实测 | 在隔离工具链环境按固定样本做 PoC |
| B-004 | `NOT RUN` | Arrow/Parquet/DuckDB 依赖不在当前 Python/Path | 列式存储无基准 | 先完成 SQLite/Raw 基线，再按需建立候选环境 |
| B-005 | `RISK` | `VehicleMrOnlineStore` 和 `MeshCatalogRepository` 初始化会写库 | 误把备份传入正式 Store 可能创建表/WAL/索引 | Archive Reader 只允许命名参数和 immutable 连接 |
| B-006 | `RISK` | `PathResolver` 第一位置参数是 `app_root` | 位置传参可能将备份误解析到其他数据根 | 强制 `PathResolver(data_root=...)`，增加回归测试 |
| B-007 | `NOT VERIFIED` | D1.2 真实 Electron MESH 工作区尚未接入 AC Mesh-Link | 只能证明文件/服务层读取，不能证明 UI 回放 | Adapter 接入后执行三种分辨率实测 |
| B-008 | `NOT VERIFIED` | 尚无真实 Renderer/Backend 性能采集 | Argus 级 FPS/RSS/首屏结论不完整 | 真实 Electron 性能基线和长时间运行测试 |
| B-009 | `BLOCKED` | `ground_unattended/index.sqlite-shm` 的修改时间从前期基线范围外出现为 2026-12-12 04:35:03，无法由当前 Harness 归因 | 不能安全宣称备份全程零修改 | 保留现场；停用任何可写访问；由用户/运行进程所有者确认来源后再做数据安全结论 |
| B-010 | `NOT VERIFIED` | 真实 Electron 默认 Authority 是 `D:\NetConsoleData-dev`，本轮未将备份根注册为默认数据源 | 未完成真实三分辨率 AC Mesh-Link UI 验收 | 在安全、明确授权的 Authority 下执行 Electron 定向验收 |
| B-011 | `NOT RUN` | 尚未采集 Renderer/Backend CPU、RSS、首屏、FPS、图表更新和取消响应 | 无法形成 Argus 级流畅度结论 | 先完成真实 Electron 启动和数据 Authority 门禁，再采集固定窗口指标 |
| B-012 | `NOT VERIFIED` | 正式 Online-MR 数据库尚未执行索引迁移 | 候选库性能不能直接等同正式库性能 | 单独完成维护授权、完整备份、迁移 Manifest、回滚和重启验证 |
| B-013 | `NOT VERIFIED` | 真实 Electron 尚未注册本次多局点数据根为安全 Authority | 只能完成 immutable Reader/SQLite 基线，不能宣称站点切换、首屏、FPS、RSS 通过 | 在用户明确授权且连接停止/回滚边界清楚后，执行小/中/大局点定向验收 |
| B-014 | `RISK` | 9 个局点的 Online-MR 文件并不都对应 AC Mesh-Link Raw；宁波12号线 Raw 755 vs Online Snapshot 5,694 | 误把聚合 Online-MR 当完整 AC 归档会造成错误数据语义和缺口掩盖 | 强制 Raw source gate；UI 分离 AC Archive、Online-MR 和旧 MR_RAW_MESH |
| B-015 | `NOT VERIFIED` | 真实 Link 分页均为全表扫描，大局点 P95 约 290 ms | 大数据局点页面首屏/翻页可能出现可感知延迟 | 先在 candidate 验证复合索引和分段分页；正式迁移遵守 B-012 |

## 安全结论

以上阻塞没有通过复制、迁移、删除或回滚备份来绕过。当前 Harness 仍只读，SHM 现场保留；在 B-009 关闭前，备份安全结论只能是 `UNKNOWN`。

多局点补充没有修改新数据根或任何正式数据。来源门禁已经阻止 Online-MR 冒充 AC Mesh-Link，但 Electron 站点切换、可视化性能和正式索引仍分别受 B-013、B-012/B-015 约束。

## D2.2 增量

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-016 | `PARTIAL` | HZL10/宁波12号线正式 Link 首查仍无业务索引，约 313 ms/35 ms | 大数据首屏和翻页仍可能有延迟 | 隔离 candidate 验证索引和分段查询，正式迁移单独授权 |
| B-017 | `NOT VERIFIED` | 本轮没有安全地将 D2.2 根注册为 Electron Authority | 三局点 GUI/FPS/RSS/首屏不能宣称通过 | 使用明确只读或隔离 Authority 做三分辨率采集 |
| B-018 | `NOT VERIFIED` | 旧 MESH v1/v2 在已见样本中为空，无法完成非空回放对账 | 旧版本 Adapter 只能完成架构设计，不能报告完全兼容 | 提供非空旧 Session，使用独立只读 Reader 对账 |
| B-019 | `DEFER` | Rust/Arrow 工具链不存在且当前瓶颈仍可由 SQLite/Renderer 优化解释 | 现在引入会扩大部署风险 | 固定端到端门槛后再做窄 PoC |

本轮新增安全结论：Production/readonly_warning 根上的 MESH 查询不再自动触发 Catalog 回填；该边界已由定向测试覆盖。

## D2.3 增量

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-020 | `PARTIAL` | 同进程 A→B→A 站点切换和取消/FPS/RSS 尚未长时采集 | 不能宣称完整交互性能通过 | 建立不写真实数据的切换 harness |
| B-021 | `BLOCKED` | 旧 MESH v1/v2 非空 Session 和字段对账不足 | 旧 MESH 完整回放无法验收 | 提供非空只读 Session，按版本建立 Adapter |
| B-022 | `PARTIAL` | HZL10 Link 冷读约 313–318 ms，正式库无业务索引 | 大局点首查/翻页延迟仍在 | 只在隔离 candidate 验证复合索引/分段查询 |
| B-023 | `RISK` | 真实根已有 WAL/SHM，D2.1 前置快照不足 | 不能对历史 sidecar 写入者归因 | 保留现场，不删除/同步/重建，另行取得文件基线 |

D2.3 已通过显式只读启动降低本轮写入风险，但只读运行不等同于正式 Authority 的完整发布验收。

## D2.4 增量

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-024 | `PARTIAL` | HZL10 History V2 完整时间窗仍约 29.5 s | 大范围历史分析仍有明显延迟 | 设计显式分段/分页或只读派生 candidate，逐段对账 |
| B-025 | `NOT RUN` | Link 候选索引没有在本轮执行，正式根禁止迁移 | 不能宣称正式 Link P95 已解决 | 获得维护授权后在隔离 candidate 验证 |
| B-026 | `BLOCKED` / `NOT VERIFIED` | 同进程 A→B→A 触及持久化激活和初始化 | 站点切换取消、缓存和长时状态未完成验收 | 建立不写真实根的只读切换 harness |
| B-027 | `NOT RUN` | 30 秒滚动 FPS、CPU、RSS 和图表更新没有可靠样本 | 没有 Argus 级 Renderer 流畅度结论 | 固定真实页面、视口、滚动脚本和采样窗口 |
| B-028 | `BLOCKED` / `NOT VERIFIED` | 非空旧 MESH v1/v2 Session 未取得 | 旧 MESH 回放和版本 Adapter 无法验收 | 提供非空只读 Session，先做 capability 探测 |

D2.4 未修改真实数据根；历史 SHM 来源不明问题 B-009 继续有效。`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`。

## D2.5 增量

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-029 | `NOT VERIFIED` | 真实 Electron 尚无 FPS、RSS、CPU、30 秒滚动和图表增量样本 | 不能把 Renderer 定向测试升级为 GUI 流畅度通过 | 在明确只读/隔离 Authority 固定窗口采集 |
| B-030 | `PARTIAL` | candidate 索引对定向 snapshot 查询有效，但宽时间窗 page 可能增加排序 | 正式索引方案不能只按单一查询迁移 | 补齐 query-shape 矩阵、空间和回滚评估 |
| B-031 | `PARTIAL` | History V2 完整大窗口仍可能约 29.5 s | 跨多日历史分析延迟高 | 设计显式分段、取消和逐段对账 |
| B-032 | `BLOCKED` / `NOT VERIFIED` | 没有非空旧 MESH v1/v2 Session | 旧 MESH 回放和字段兼容无法验收 | 获取授权的非空只读样本 |
| B-033 | `RISK` | 正式根 WAL/SHM 历史来源仍无法归因 | 不能宣称 sidecar 全程未被其他进程写入 | 保留现场，不删除/同步/重建，等待所有者确认 |

D2.5 没有修改真实数据根或正式数据库。`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`、`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN`。

## D2.6 增量

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-034 | `BLOCKED` | 真实只读根的 Site activation 需要显式授权 | 同进程 A→B→A 不能安全执行 | 提供不写 Registry 的切换 harness 或明确隔离授权 |
| B-035 | `PARTIAL` | History 7d/30d 仍是宽查询，事件受 1,000 条上限影响 | 大范围回放和取消未完成 | 时间段计划、每段预算、取消和逐段对账 |
| B-036 | `BLOCKED` | NB6 非空旧 MESH schema 与当前 Repository 不兼容；v1/v2/v3 compact 样本为空 | 不能报告旧 MESH 回放 PASS | capability reader、版本字段映射和脱敏回放 |
| B-037 | `PARTIAL` | HZL10 Syslog 真实样本约 17,904 匹配记录，未达几十万行；page_size 影响诊断口径 | 大列表滚动和 total 契约未完成 | 更大真实 registry、exact/estimated total 和 cursor 分页 |
| B-038 | `NOT VERIFIED` | CPU 固定窗口、30 秒 FPS/RSS、ECharts 更新和取消证据不足 | Electron 性能只能 PARTIAL | 固定 CDP 采样协议和稳定长时运行 |
| B-039 | `RISK` | 真实 root 的 `index.sqlite-shm`/`-wal` 历史来源仍无法归因 | 不能宣称 sidecar 全程零写入 | 保留现场，等待数据所有者/进程所有者确认 |

D2.6 未修改真实数据根或正式数据库。`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`；`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN` 继续有效。

## D2.7 增量

| ID | 状态 | 阻塞/风险 | 影响 | 解法 |
| --- | --- | --- | --- | --- |
| B-040 | `PARTIAL` | 旧 MESH v1 Reader 尚未接入现有 MESH API/Renderer | 页面级 replay、暂停和时间定位不能验收 | 通过 capability factory 接入独立 Adapter，保留 schema/source 状态 |
| B-041 | `NOT VERIFIED` | A/B/A 服务层通过，但浏览器旧请求取消和旧响应覆盖尚无长时实测 | 不能宣称全部页面异步切换安全 | 固定真实页面、切换节奏、Abort/response generation 和结果对账 |
| B-042 | `PARTIAL` | History V2 大范围仍未分段、取消、逐段对账 | 7d/30d 大范围分析和更新可能受单请求上限影响 | 实现 segment plan、预算、取消 token、逐段合并 |
| B-043 | `PARTIAL` | Syslog 当前真实窗口约 17,904 条匹配记录，未达几十万行 | 长列表滚动和大规模 RSS/FPS 未形成证据 | 获取授权的更大 registry，先验证 cursor/摘要缓存 |
| B-044 | `RISK` | 源根 WAL/SHM 已存在，历史来源和打开期间写入者未知 | 不能宣称 sidecar 全程零写入 | 保留现场，取得静止窗口或经过一致性验证的隔离副本 |

D2.7 未修改真实数据根或正式数据库。`PRODUCTION_DATA_MODIFIED=0`、`DATABASES_REMOVED=0/0`；`SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN` 继续有效。
