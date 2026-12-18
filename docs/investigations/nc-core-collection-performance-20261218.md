# NetConsole 全业务采集架构与性能整改审计矩阵

日期：2026-12-18
产品分支：`codex-A/nc-core-collection-performance-20261218`
基线：`c8c6b7e0`
当前产品提交：`b7f19160`

## 结论边界

本矩阵是 R0 的静态调用链审计与本轮定向回归汇总，不是现场性能验收。状态含义：

- `PASS（定向）`：本轮针对性代码和测试证据通过。
- `PARTIAL`：部分链路已验证，仍有业务或环境边界未覆盖。
- `NOT_TESTED`：本轮没有执行对应动态业务或性能测试。
- `NOT_VERIFIED`：已有代码/测试入口可定位，但本轮没有证明现场行为、吞吐或长期稳定性。

## 全业务矩阵

| 业务 | 来源 → 采集 | 原始落地 / 事实 | 查询 / 展示 / 导出 | 本轮状态 | 证据与缺口 |
| --- | --- | --- | --- | --- | --- |
| 地面无人值守 / Quick Ping | `ground_unattended_router.py` → `application_service.py` → `quick_ping.py` | `quick_ping.py` 写原始样本、状态与事实 | Ground API、历史查询与导出 | `PARTIAL` | Ground 历史归档相关回归包含在本轮 `101 passed`；未做本轮联合吞吐、落地延迟、取消恢复 |
| Heartbeat / Fleet Ping | `heartbeat_supervisor.py`、`fleet_ping.py` | 批量投影与摘要写入 | `ground_unattended_router.py`、时间轴/历史查询 | `PARTIAL` | 已定位批量投影和跨午夜测试并通过相关隔离回归；未做长时间连续运行与大窗口 P95 |
| 主备链路 / RTT / Loss | Ground Ping 任务链路 | 状态、丢包事件与归档由 Ground Repository 管理 | Ground API、历史回放 | `NOT_VERIFIED` | 未做主备切换、连续丢包事件去重及实时/历史并发压测 |
| MR 原始日志与解析 | `online_mr/collection_service.py` | `online_mr_session_store.py` 写 raw、parsed 与会话库 | `online_mr_router.py`、`query_service.py` | `PARTIAL` | Online MR 采集任务/查询隔离回归通过并计入本轮 `101 passed`；同步 EventBus 与逐事件 SQLite 写入是待实测性能风险 |
| Syslog 接收与查询 | `syslog_runtime.py` UDP 入队、原始归档、解析 | `commit_wmesh_projection_batch` 批量形成事实投影 | `/syslog-records` 过滤、分页与原文回读 | `PARTIAL` | Syslog 手工关联/历史契约回归通过并计入本轮 `101 passed`；未做本轮 20k burst、写锁和多业务联合压测 |
| MESH AC 刷新与历史 | `ac_mesh_link_router.py` → `mesh_link_refresh_service.py` | staging、原子替换、snapshot 持久化 | `mesh_link_query_service.py` | `PARTIAL` | MESH Web 契约回归通过并计入本轮 `101 passed`；未做连续刷新、缓存生命周期和历史并发实测 |
| AC / FIT-AP 资源 | `h3c_ac_collect_service.py` | RawCaptureStore、AC 资源与 FIT-AP 事实 | AC API、AP 资源查询 | `PARTIAL` | 原始默认保留；H3C/raw 定向 `49 passed`；未做真实设备、长稳及多 AC 压力 |
| 轨旁 AP 光衰 | `trackside_optical_collection.py`、交换机/H3C collector | 交换机完成即写；FIT-AP 按 AC 结果写；共享连接预算 | 轨旁 AP API/导出 | `PASS（定向）` | 采集管理 `238 passed`；并行、早落地、成功行释放已覆盖；现场与真实规模性能未验证 |
| 交换机接口 / LLDP / 光模块 | Trackside switch collector | Repository facts、raw artifact | 轨旁 AP/设备详情 | `PARTIAL` | 与轨旁 AP 共享本轮并行链路；未做大规模设备响应回放和写锁压测 |
| 设备管理 | `device_management_router.py`、device task service | `devices.db` latest snapshot | 设备列表/详情/光衰/导出 | `NOT_TESTED` | 已有 API 测试入口；本轮未执行设备管理完整定向套件 |
| 基础资料 / 组织结构 | 组织、线路、站点和工程服务 | 关系库、设计资料和投影 | 组织树、设计点位、关联页面 | `NOT_TESTED` | 本轮不修改工程归属；未执行多局点切换和关联一致性动态验证 |
| 普通 SSH / Telnet | `netmiko_connection.py` | 普通 SSH 不写 Host Key；Telnet 保持原链路 | 控制台、设备任务 | `PASS（定向）` | 普通 SSH Host Key 持久化已移除；Netmiko/HostKey 相关 `54 passed` |
| SSH 中转 / SFTP | `site_ssh_relay.py`、`file_transfer_service.py` | 仅中转/SFTP 保留必要进程内严格校验 | 中转终端、文件管理 | `PASS（定向）` | 中转/SFTP 回归通过；未做跨重启现场连接验收 |
| 内部控制台 | `terminal_router.py`、`terminal_workspace.py` | 会话记录与导出 | WebSocket、历史与 FileResponse 导出 | `NOT_TESTED` | 已定位同步历史导出潜在大窗口风险；本轮未实测大历史导出 |
| Quick Ping | `network_tools` / Ground 任务入口 | JSONL/任务结果及状态 | 工具页与任务中心 | `NOT_TESTED` | 未将已有局部 Ping 测试扩展为全业务联合测试 |
| 任务中心 | Task Repository / Job Center | SQLite task snapshot/result | 任务状态、结果与回放 | `PARTIAL` | 旧内联结果校验缓存已限为 128 项 LRU；未做高并发任务状态 P95 |
| 运行日志 | App logger、运行时日志 | 文件日志与既有保留策略 | 日志查询/诊断 | `NOT_TESTED` | 未做日志高频读取、轮转和大文件查询性能测试 |
| 历史回放 | Ground/MR/Syslog/MESH 各自查询服务 | 原始归档与派生事实 | 时间轴、Navigator、历史 API | `NOT_TESTED` | 未做实时采集与多源历史回放同时运行 |
| 多局点切换 | Site context / PathResolver | 站点边界数据库与文件 | Site 切换后的 API/Renderer | `NOT_TESTED` | 未访问 Dev Authority；本轮只使用隔离 fixture |
| Excel / CSV / JSON 导出 | 各业务 API 与 Export Worker | 项目 Workspace 证据/制品目录 | 下载、报告与离线包 | `NOT_TESTED` | 未做本轮全业务导出及大结果流式验证 |
| 轻量包导入 / 导出 | 既有 package/import services | 隔离包与目标数据根 | 离线恢复与重复导入 | `NOT_TESTED` | NC-FIELD-069 为既有独立证据，本轮不重复宣称统一回归 |
| 数据库重建 | Repository/maintenance 工具 | Candidate/归档数据库 | 维护报告 | `NOT_TESTED` | 未做 schema/索引重建和 WAL/SHM 恢复演练 |
| 历史归档维护 | Archive/catalog/manifest | 原始归档、索引和保留策略 | 回放与维护 API | `NOT_TESTED` | 未做保留期清理、摘要校验和异常恢复 |

## 已落地整改

1. R1/R2：交换机与 FIT-AP 分支并行；统一 Semaphore 限制设备连接；交换机结果完成即持久化；FIT-AP 每个 AC 结果回调持久化并释放成功行；普通 H3C/AC/FIT-AP 原始响应默认保留。
2. R3：普通 Netmiko SSH 直接返回已建立连接，不再调用 HostKeyManager/HostKeyTrustService 或更新 known_hosts；SSH 中转与 SFTP 使用的独立 Host Key 链路未删除。
3. R4：Online MR 关闭会话释放实时缓存；连接健康终态最多保留 128 项；Task Repository 兼容旧结果校验缓存最多 128 项并按访问顺序淘汰。

## 本轮验证与限制

- PASS：Ground/MR/Syslog/MESH 隔离回归 `101 passed, 1 warning`；采集管理 `238 passed`；H3C/raw `49 passed`；Renderer 设置页 `12 passed`；Netmiko/HostKey/中转/SFTP `54 passed`；缓存/任务相关 `189 passed`；Ruff、py_compile、diff check、Change Impact L2。
- 未执行：真实设备、Production、Dev Authority 写入、虚拟机、安装态、低配资源限制、20 并发真实规模、联合回放、8/24 小时长稳、全 Python/Renderer/Electron 全量和 R10 候选包。
- 不将静态调用链、合成 fixture、既有测试或单模块 PASS 解释为全业务性能 PASS。
