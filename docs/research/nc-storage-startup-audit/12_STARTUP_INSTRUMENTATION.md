# Phase C｜12 Startup Instrumentation

状态：`PASS`（代码与定向测试）；正式真实 Electron 启动关联验证：`NOT VERIFIED`

## 开关与输出契约

详细画像仅在以下环境变量同时被应用启动链传递时启用：

```text
NETCONSOLE_STARTUP_DETAILED_PROFILE=1
NETCONSOLE_STARTUP_CORRELATION_ID=<Electron 生成的 correlation id>
```

画像写入 Backend 已有 stdout，不新建日志数据库、不访问数据根外的文件。事件名固定为：

```text
netconsole.electron_backend.startup_detailed_profile
```

每条 JSONL 至少包含 `correlation_id`、`phase`、`status`、`elapsed_ms`；阶段完成/失败时增加 `duration_ms`。输出失败不会使正常启动失败。

## 覆盖阶段

- Electron `StartupTimeline`：stage start/end、milestone、性能汇总均带 correlation；Backend child environment 继承同一 ID；
- 既有 `startup_sql_profile`：在存在 correlation 时补充同一字段，保留原 SQL count、SQL duration 和 slowest SQL；
- Backend：`create_app`、active site resolve、devices database initialize、Ground repository/supervisor/application service；
- `Database.initialize`：connect、configure、schema、additive updates、backfill、integrity check、schema version、commit、checkpoint 等阶段标记，以及 SQLite connection counter；
- Ground：AP identity index、Quick Ping `.part` 清理、manifest restore、manifest 数量/字节和 recovery write 计数；
- Online MR：session directory 数量、metadata reads/bytes、匹配结果和 Python sort 时间；
- MESH：catalog backfill 的 profile/source/detail 计数和持续时间。

## 验证

本轮合成 benchmark 生成：

- `phase-c-startup-profile.jsonl`：210 条 JSONL 事件；
- 75 个 correlation ID；
- 11 个阶段/计数器名称；
- `tests/test_startup_detailed_profile.py`：2 passed；
- `tests/test_electron_runtime.py`、架构测试和新 profile 测试合计：59 passed，1 个已有依赖弃用 warning；
- `apps/desktop_electron` `pnpm typecheck`：PASS。

## 尚未声称的内容

本轮没有启动正式安装包，也没有在 Production/Dev Authority 上做 cold/warm 复测。因此 Electron 到 Renderer ready、真实 OS cold cache、真实磁盘锁等待和真实数据规模仍是 `NOT VERIFIED`，不能由本 JSONL 证据替代。
