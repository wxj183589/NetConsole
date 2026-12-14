# D2.4｜核心数据链路优化与真实历史数据接入实施报告

日期：2026-12-12  
范围：NetConsole 旧版；真实数据只读；不包含 NetConsole-Next。

## 结论

状态：`PARTIAL`。Heartbeat、AC APS、AC Mesh-Link 和 History V2 归档读取已完成代码修改并通过定向回归；三局点真实 Electron API 已实测。站点同进程 A→B→A、30 秒滚动 FPS/RSS/CPU、非空旧 MESH Session 仍未形成通过证据。

## 已实施修改

- Ground Heartbeat 将当前 MR 的身份投影与 Link 明细读取分离，使用批量 AP 身份解析，避免为 Heartbeat 物化全部 Link 行。
- AC APS 列表路径使用资源范围内的交换机上下文，详情路径仍保留完整上下文。
- AC Mesh-Link 使用实际物理 AP MAC 的定向 AP 索引，并增加受 DB/WAL 文件签名和 MAC 集合约束的有界进程缓存。
- History V2 归档根支持数据根、`sites` 根和站点归档根三种只读解析方式；路由按活动 Site 解析，不再固定 HZL10；可用时间范围使用有序边界查询和有界缓存。
- 增加 Heartbeat、AC APS 的环境门控分段 profile，默认关闭。

## 真实证据

| 链路 | 优化前 | 优化后 | 结果 |
| --- | ---: | ---: | --- |
| HZL10 Ground Heartbeat | 约 1,152 ms API；身份增强 1,047.64 ms | 约 101 ms API；总 profile 91.99 ms | `PASS` |
| HZL10 AC APS | 约 547 ms API；上下文 302.88 ms | 约 356 ms API；上下文 104.95 ms | `PASS` |
| HZL10 当前 Link | 首次约 939 ms | 定向索引冷读约 470 ms；同进程缓存约 328 ms | `PARTIAL` |
| HZL10 History V2 24 h | 原始全窗约 29.5 s | 四指标 24 h 约 1.20 s | `PASS`（有界窗口） |

三局点实测明细见 `90_D2_4_THREE_SITE_PERFORMANCE.md`。

## 数据安全

本轮以只读模式打开真实数据根：`D:\NetConsoleData.pre-1.5.24-20261209`。未执行 Schema、索引迁移、VACUUM、checkpoint、WAL/SHM 删除或采集配置修改；canonical `index.sqlite` 未被本轮观察改写。但 `-wal/-shm` 伴生文件已有现场时间，写入来源无法由本轮归因，因此继续保留 B-009，不能宣称来源根全程零修改。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
SOURCE_ROOT_SIDECAR_MUTATION=UNKNOWN
COMMIT=NOT RUN
PUSH=NOT RUN
```

## 未完成

- 同一进程站点切换需要安全的只读切换 harness 或明确授权的隔离 Authority。
- 旧 MESH v1/v2 非空 Session 不在当前可用证据中，不能宣称回放完成。
- Renderer 30 秒滚动、FPS、CPU、RSS 和图表交互未采集。
- 正式数据库索引迁移未执行；候选索引收益未形成 D2.4 实测。
