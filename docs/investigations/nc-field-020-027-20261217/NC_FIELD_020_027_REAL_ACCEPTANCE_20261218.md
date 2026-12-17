# NC-FIELD-020～027 第二轮补充修复及真实验收

日期：2026-12-18
范围：NetConsole 旧版，现有 Worktree `nc-field-020-027-20261217`
产品分支：`codex-A/nc-field-020-027-20261217`
基线产品 Commit：`122a1d8f`
任务状态：**PARTIAL**，不合并 `main`，不进入正式发布。

## 1. 验收边界

本轮保留第一轮 NC-FIELD-020～027 的已有修复，只补齐真实归档对账、查询契约、device_time 投影、回归测试和真实 Electron 证据。未修改 NC-FIELD-013～019，未启动 NC-FIELD-028～067；028～067 继续保持 `DESIGN_PENDING`。

真实 Electron 使用 1920×1080 视口、`D:\NetConsoleData-dev` 的 `hzdt-09` 站点和历史回放/只读模式：

- `SiteDataMode=READ_ONLY`
- `CollectionMode=DISABLED`
- `PlaybackMode=ENABLED`
- 未启动真实设备采集
- 未访问或修改 `D:\NetConsoleData`

## 2. NC-FIELD-022：主备管理 IP 真实 Ping 对账

### 2.1 证据范围

站点：`hzdt-09`。
运行：`quick-ping-6a8d5a5c5db94dc08ba7cdcad0c824e9`。
时间：2026-12-17 18:39:13.947+08 ～ 21:59:59.841+08。
数据库：`D:\NetConsoleData-dev\sites\hzdt-09\files\rail_transit\ground_unattended\index.sqlite`。

逐层链路：

1. 原始 `.ndjson` 记录的每个样本携带目标 IP、序号、时间、RTT 和 `ok`/超时结果；主、备目标没有合并。
2. 数据库 `quick_ping_samples` / 统计结果按 `target_ip` 分开：主用 `10.82.24.238`，备用 `192.168.38.249`。
3. 丢包事件按目标地址分别聚合。
4. 归档读取服务按目标 IP 扫描，并受 `limit=2000`、扫描字节预算和 cursor 约束。
5. Backend API 对两个目标分别返回统计、样本和丢包区间；Renderer 图表使用两个独立目标系列。

### 2.2 原始样本与数据库统计

| 目标 | 角色 | DB 发送/成功/丢包 | 原始嵌套样本成功/丢包/总数 | 首个确认丢包 |
| --- | --- | ---: | ---: | --- |
| `10.82.24.238` | PRIMARY，train38 | 22314 / 6221 / 16093 | 6228 / 16093 / 22321 | 18:39:17.495+08，seq=12，timeout |
| `192.168.38.249` | BACKUP | 22317 / 6235 / 16082 | 6241 / 16082 / 22323 | 18:39:47.893+08，seq=162，timeout |

两路原始数据的丢包数与数据库统计完全一致；原始样本比中断时的数据库统计多出少量后续成功样本，说明运行在中断/快照更新边界结束，不能把两个 `sent` 总数简单当作同一时刻的点对点快照。该差异已保留为证据限制，没有通过补写或重算真实数据库消除。

归档文件摘要：

- PRIMARY 压缩片段 SHA-256：`e6e25648a3c01de62fba786d63e5906536b8efda9c06e36140c836fc900fb2a2`
- BACKUP 压缩片段 SHA-256：`70305f54c4243b0fd01c547b9ac0b2d3f7db52b7e833f943d05dff9675ecfe48`
- 采集 manifest：interval 200 ms，timeout 1000 ms。

### 2.3 API / Renderer 只读观察

同一真实运行通过 Renderer bridge 的 API 请求分别查询：

- PRIMARY：返回 2000 个有界样本，其中成功 1869、丢包 131；
- BACKUP：返回 940 个样本，其中成功 906、丢包 34；
- 返回体包含 `statistics`、`second_loss_buckets`、`has_more`、`next_cursor`、`scanned_bytes` 和预算状态；没有一次性把完整归档加载到 Renderer。

真实 Electron 截图包含 Peer AP 的 0～100 RSSI 坐标和缺失端点/梯形展示：

[1920×1080 Electron 证据](evidence/nc-field-020-027-real-electron-1920x1080.png)

**状态：`PASS_WITH_EVIDENCE_CAVEATS`**。丢包存在且主备统计独立；数据库统计与原始丢包数对账通过。由于运行中断造成统计快照与原始样本成功数少量滞后，且没有进行现场设备实时复测，不升级为无条件 PASS。

## 3. NC-FIELD-024：设备时间缺失根因和修复

### 3.1 根因

真实 H3C Syslog 原文包含设备报文时间，例如：

`<189>Dec 17 18:35:16 2026 HZL09-LC38-MR-CT %%10WMESH/5/MESH_LINKDOWN...`

解析器已能从 PRI 189、年份和 H3C WMESH 文本生成 `device_time`，并独立保留 `receive_time`。原始 NDJSON 层的 `device_time=""`、`event_type=""`、`parse_status=PENDING` 是原始采集层待解析记录的正常状态；结构化 WMESH 事件已经有设备时间。现场页面缺失时间的直接原因是历史查询/legacy DTO 没有把解析后的 `device_time` 完整投影给 API/Renderer，而不是解析器不支持该现场格式。

本轮在 `raw_query.py` 和 `application_service.py` 补齐：

- legacy 原始 Syslog enrichment 的 `device_time`；
- 结构化事件 DTO 的 `device_time`、`data_quality` 和 `clock_offset_ms`；
- API 到 Renderer 的时间字段保持设备时间和接收时间分离。

### 3.2 真实与隔离验证

- 真实结构化查询中的 `MESH_LINKUP` 样本返回 `device_time=2026-12-17T18:37:40.000+08:00`、`receive_time=2026-12-17T18:37:40.142+08:00`、`source_ip=192.168.38.249`、`hostname=HZL09-LC38-MR-CT`。
- 复制 20 条真实 HZL09 WMESH 原始行到 `reparse-candidate` 隔离副本，重新解析后查询返回 8 条 link-up，设备时间、接收时间、来源 IP 和事件类型均存在；没有写回真实数据库。
- 本地 UDP 回环测试使用现场样例覆盖接收、解析、存储、查询和字段断言。
- 真实 Electron Syslog 表已观察到设备时间、接收时间、来源 IP、身份状态和原始日志字段。

**状态：`PASS_WITH_EVIDENCE_CAVEATS`**。解析、隔离重解析、UDP 回环、真实 API 和 UI 投影均通过；未批量重新解析或修改真实历史数据库，现场安装态还需单独复核。

## 4. NC-FIELD-026：四类 Syslog 独立查询与分页

### 4.1 实现边界

此前风险是全局分页后再由前端对当前页分类。本轮将分类条件下沉为 Backend `event_category` 查询契约；四个类别分别维护 items、total、page、page_size、diagnostics 和加载/取消状态。Renderer 没有一次性加载全部 Syslog 后分类。

类别映射：

| 类别 | event_type | 真实总数 |
| --- | --- | ---: |
| WMESH 主链路切换 | `MESH_ACTIVELINK_SWITCH` | 467 |
| WMESH 链路断开 | `MESH_LINKDOWN` | 413 |
| WMESH 链路建立 | `MESH_LINKUP` | 409 |
| 其他日志 | 非上述三类/未知 | 2645 |

使用真实运行、`page_size=100`、升序时间查询：四类均取得独立 page 1/page 2，page 1 与 page 2 无重复，边界时间连续，返回事件类型与类别一致。真实 API 请求每页均有 `files_considered=4`、`records_scanned=3934`、正确 `matched_count` 和 `returned_count=100`，未把全量记录传给 Renderer。

### 4.2 页面证据和边界

真实 Electron 1920×1080 页面观察到四类表格、独立总数/分页、时间字段、来源 IP/身份状态、详情入口和原始日志字段：

- [四类 Syslog 总览](evidence/nc-field-020-027-real-electron-syslog-categories.png)
- [WMESH 链路断开](evidence/nc-field-020-027-real-electron-syslog-link-down.png)
- [WMESH 链路建立](evidence/nc-field-020-027-real-electron-syslog-link-up.png)

排序、时间筛选、跨页连续加载和旧路由兼容行为已有自动化覆盖；导出仍复用现有“整次原始 Syslog/按时间范围原始 Syslog”契约，本轮没有虚构为四类各自独立导出范围。

**状态：`PASS_WITH_EVIDENCE_CAVEATS`**。独立查询、总数、分页和跨页去重通过；导出范围仍是原有 Syslog 语义，真实大日志长时间滚动和安装态旧路由仍需补充。

## 5. NC-FIELD-027：剩余可执行修复

已完成或验证：

- 主备管理 IP 统计、丢包事件按目标分组；
- 曲线与事件使用同一采集时间语义，保留设备时间/本地时间字段；
- Quick Ping 查询继续使用有限 `limit`、4 MB 扫描预算和 cursor，不提高上限、不取消预算、不无限累积 Renderer 缓存；
- Syslog 查询按类别独立分页；
- Renderer 行为测试覆盖实时跟随/暂停边界、页面切换、参数变化取消和旧响应隔离；
- 真实 Electron 使用历史回放只读模式，观察到 Peer RSSI 0～100、梯形/缺失端点、主备查询结果、Syslog 四表和设备时间。

保留为 PARTIAL 的部分：大范围历史时间窗口的连续浏览仍受现有 History V2/Navigator 服务端分页预算约束；本轮未引入新的查询引擎、数据库、压缩或前端无限缓存，也未完成 30 秒交互 FPS、安装态资源释放和现场设备实时采集的量化验收。

**状态：`PARTIAL`**。

## 6. 测试、性能和回归口径

### 6.1 最终测试口径

- Backend 定向回归：5 个测试文件，**127 passed，1 skipped，1 warning**。
- Renderer 定向回归：8 个测试文件，**76 passed**。
- Renderer `vue-tsc --noEmit -p tsconfig.json`：**PASS**。
- Renderer 全量 `pnpm test -- --reporter=dot`：**270 个测试文件通过，1973 个测试通过**。过程中输出了既有测试环境对 `localhost:3000` 的连接拒绝/`socket hang up` 噪声，但 Vitest 进程以 exit 0 完成，未形成失败测试。
- `git diff --check`：**PASS**。
- Change Impact Audit：**L2**，无共享高风险区域命中，要求当前模块定向消费者验证；命令 exit 0。
- Canonical `scripts.quality.local_gate --mode auto`：**PASS**（root-layout、workspace-layout、Change Impact、Ruff、Python direct `72 passed, 1 skipped, 1 warning`、Renderer direct `9 files / 116 passed`、git-diff-check；Electron/architecture 本轮不适用）。

初始修复报告中的“Renderer 65 passed / 正文 62 passed”不是本轮最终口径；本轮最终口径为 Renderer 270 files / 1973 tests 全量通过，并另列定向回归 8 files / 76 tests。本轮仍不把原有能力、回归测试和真实现场验收混为一项。

### 6.2 真实归档分页性能

真实 Syslog 四类别 page 1 查询，`page_size=100`，20 次端到端 Renderer bridge 测量：

- P50：73.1 ms
- P95：77.7 ms
- 最大：98.1 ms

同一只读 Electron 会话进程观察值（用于基线，不是发布门禁）：Renderer 约 862.9 MiB，Backend 约 305.2 MiB，Electron 主进程约 117.5 MiB；Renderer 内存仍偏高，不能据此宣称性能验收通过。30 秒图表 FPS、连续缩放/平移、Syslog 长时间滚动、A→B→A 局点切换后的量化资源释放和安装包运行态尚未完成，标记 `NOT VERIFIED`。

## 7. 数据安全与证据完整性

- `D:\NetConsoleData` 未访问、未修改。
- `D:\NetConsoleData-dev` 只读回放；未同步 Production、未复制完整 Site/数据库根、未启动真实采集。
- 验收前后 `hzdt-09` `index.sqlite` SHA-256 均为 `0610BABB2EEF717062D5ED1E92E4E69A4E49994D9632488576A81B8ADA8B5D12`，文件长度 48,615,424，LastWrite UTC 未变化。
- 截图和性能证据均位于本任务报告目录；未把数据、截图或临时目录写到 `D:\study` 根目录。

## 8. 最终矩阵

| 编号 | 最终状态 | 说明 |
| --- | --- | --- |
| NC-FIELD-020 | PASS_WITH_EVIDENCE_CAVEATS | 0～100 RSSI 展示和真实 Electron 图表证据；安装态未验 |
| NC-FIELD-021 | PASS_WITH_EVIDENCE_CAVEATS | Peer 梯形/缺失端点证据；大数据图表性能未验 |
| NC-FIELD-022 | PASS_WITH_EVIDENCE_CAVEATS | 主备真实归档对账通过；中断快照存在少量成功数滞后 |
| NC-FIELD-023 | PASS_WITH_EVIDENCE_CAVEATS | 独立 Syslog 导航移除及内部页面保留；旧路由安装态未验 |
| NC-FIELD-024 | PASS_WITH_EVIDENCE_CAVEATS | 根因定位、DTO 修复、隔离重解析、UDP 回环、真实 API/UI 通过 |
| NC-FIELD-025 | PASS_WITH_EVIDENCE_CAVEATS | 来源 IP、身份状态和原始日志保留；现场冲突样本未验 |
| NC-FIELD-026 | PASS_WITH_EVIDENCE_CAVEATS | 四类独立查询/总数/分页/跨页去重通过；导出沿用原始范围契约 |
| NC-FIELD-027 | PARTIAL | 有界查询和交互边界完成；大范围连续历史与量化性能/资源释放未完成 |

后续不启动 NC-FIELD-028～067 的通信质量统一模型、新数据库引擎、压缩/冷热分层、MR 合并或新分析工作区。
