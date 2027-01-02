# D31 / T06：Online MR 迟到原始日志触发安全重建

**状态：修复现有解析入口的错误命中；T06 部分验证，未结项。** 基线 `3e2f6c8e88d5642829421996f97a8c228dfad6bd`，实现和完整测试 `109cbb9223a074ea1a3579580595853b4ca00c7f`。

## 实际链路和根因

在已完成采集的 Online MR 会话里，已存在的原始 MESH 文件追加或补入另一个终端原始日志时，真实 session detail 已标记解析库 `stale`。`POST /api/online-mr/sessions/{id}/ensure-current` 会注册 `force_reparse=false` 的 `online_mr_parse` 任务。原基线在真实 ASGI 和注册处理器中复现：`OnlineMrParsedDatabaseUpgradeService.rebuild` 仅根据 SQLite Schema/capability 兼容就返回 `CURRENT/cache_used=true`，把**新源指纹**写入状态旁文件，但没重建旧库，晚到记录仍不存在。

此次让非强制 Worker 按已发布 SQLite 中最新成功解析记录判断复用：会话、当前解析器、成功状态及已发布输入指纹必须同时吻合，输入再次检查无变更；不能用状态旁文件声称旧库已包含当前输入。版本没变但输入增加时，仍用既有的独立 `.upgrading`、SQLite 完整性/业务投影检查、回滚副本和原子单文件替换。不自动降级更新的 Schema；显式强制操作仍不走缓存。校验之后及复制/检查旧库之后再检查输入修订；发现变化不发布候选，并清除该次候选和未发布回滚临时文件。未改解析器、归档读取器、D28 候选、现有 UI 或数据库 Schema。

D15/D20 是 AC 归档身份与同批钻取，D21 是 Ground 归档明确 WMESH 事件，C07/C07b 是隔离实时 Raw 回执。D31 不重复它们；这是 Online MR 既有离线重建路径，不是通用附件上传器、新 Collection Bundle 入口或按文件名合并多个现场站点。

## 合成数据和证据

真实 FastAPI 路由、任务登记、真实 Linux `netconsole.background_worker` 进程及实际协议事件回流、SQLite 与 HTTP 读回。启动测试适配器不等同 Windows/Electron 启动或现场采集。初始一条 MESH 记录；晚到一段 MESH 历史字节和独立的终端监视 WMESH 事件文件，同时补入一条不合格 MESH 记录。产品仅只读使用这些原始数据；由合成测试进行追加、错站布置和故障写入。

| 原料（合成） | SHA-256 |
| --- | --- |
| 原 MESH 前缀 | `ac9173894fef06830ace17bf7d60b94ec1c68211e71f5b72c84fd94181d72528` |
| 独立制作的迟到 MESH 段（含坏记录） | `8384d8e2432f64f4dccde7eaad8d38e4d4d9d2066ce8bb1c5d16efaacb0b674a` |
| 独立迟到终端监视日志 | `488ec6b0e4859066e34017a7ca72012e1f0f8b2258d9221f8cdbb6a04bc53ff8` |

- Schema 仍相同；即使事先存在声称最新指纹已经 `CURRENT` 的旁文件，也实际重建：主链路事实 1→2，终端明确切换事件 0→1，坏业务记录成为诊断而不是样本。新库可通过实际 session detail、主链路业务表、原始尾部和时间线读取。旧库回滚副本逐字节匹配上一版；重启后同输入 `ensure-current` 不派新任务，手动非强制重跑命中旧已验证快照且不改库修订。错站请求返回 404，不启动任务或写入该站的解析库。
- 时钟按来源分开核对：2026-11-01 原 MESH 采集前缀 `10:00:04.000` 独立于设备报告 `09:59:59 UTC Sun 11/01/2026`；只根据这组已观测数据产生 −5,000 ms 锚点。终端事件 `09:59:58.496` 源自该终端原记录，不取文件 mtime。晚到输入的测试文件 mtime 为 2026-12-14 12:00 UTC，只是文件系统属性，不是设备时钟、观测时钟或可信接收回执。缺钟 MESH 记录的 SQL 存 `device_clock=NULL,time_source=collector_prefix`；未增补以系统时区为证据的时间。
- 使用既有 `EngineeringContextQueryService` 和有有效期/关系 ID 的台账，在 session detail 以原会话 `started_at` 读取原 MR 当时的车辆关联。实际另一 MR 虽为当前车载设备，但在旧会话时刻没有有效记录，历史仍 `unconfirmed`。工程关系逻辑表和原会话 metadata 保持不变，测试常规 APP 启动的 AP 派生索引不计为工程历史证据。该验证不是按每条 MR 观测重建 AP/区间，也不把旧版 AP 的当前索引派生变成 as-of 证据。
- **独立时间显示缺口，未修：** `GET /api/online-mr/sessions/{id}/business-table?table=main_link` 对缺原设备时钟的行仍返回等于采集前缀的旧兼容 `device_time="2026-11-01 10:00:07.000"`，而未回显 `collector_time` / `time_source`。SQL 中原时钟仍为空；API/UI 可能将回退值当成实测设备时间。这项需单独评估 DTO、排序和前端展示兼容。独立 `/database-summary` 契约已由 [D30](D30-online-mr-database-summary-response.md) 修正；D31 此处读取实际 session detail 中的 summary。
- 致命坏日期在真实 Linux Worker 返回非零且任务 `FAILED`，同坏输入抑制重复自动尝试，旧库仍可读。单独注入校验后新增字节、旧库复制期间新增字节，也验证旧库原样、候选与未发布回滚临时文件不残留。未声称跨采集写入和数据库替换原子提交。

## 边界与回归

旧生产 `raw_fingerprint` 仍只含相对路径、大小、mtime。这次在合成环境**实证其上限**：如果修改内容却保持同样的长度与 mtime，元数据指纹可不变，非强制解析仍可能命中旧结果。不会把它称为内容 SHA 或来源证明。表中的 SHA 由独立测试核对原样，不是运行时新增的可信内容清单。必须有受信的完整性证据和静止输入或受管快照，才适合进一步声称设备/文件来源可追溯或跨写入稳定。无产品级多文件交接协议、按记录工程追溯、现场长期运行或 Windows/Electron 验收，T06 仍为部分证明。

- D31 定向 8 个；相关合并 Python 回归 107 通过，3 个固定基线亦失败，均为 Linux 上默认 Windows 工具路径（iperf3）在应用逻辑之前被拒；以固定基线原模块重放验证。Vue 5 文件/60 测试通过，架构 12/12、Ruff、Git 差异检查通过。
- 同口径产品源文件 492,820→492,863 行（+43）。不改 main，不发布、打包或访问任何真实档案、生产数据库、现场或本地电脑；仅受管 Linux 云端 TEST。当前子智能体没有独立可核验的模型/推理档位标识，不推测。
- 复跑：在隔离 TEST `NETCONSOLE_DATA_ROOT` 且 `NETCONSOLE_ALLOW_PRODUCTION_WRITE=0`、`NETCONSOLE_COLLECTION_MODE=disabled`、`NETCONSOLE_RUNTIME_MODE=test` 下，用受管 Python 3.13.5 执行 `python -m pytest -q -s tests/test_d31_online_mr_late_raw.py`。真实 Worker 通过当前 Python 解释器运行，不依赖外接工具。
