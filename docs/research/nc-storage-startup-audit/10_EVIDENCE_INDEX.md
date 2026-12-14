# 10 证据索引与执行记录

## 代码/配置证据

| 证据 | 用途 |
| --- | --- |
| `config/storage_registry.yaml` | 133 stores、193 table rule names、数据类别和 authority/lifecycle 声明 |
| `src/netconsole/core/paths.py`、`docs/storage/DATA_LAYOUT.md` | 数据根、局点、runtime、Ground/MESH/Online MR 物理布局 |
| `src/netconsole/core/database.py:2617-2835,3098` | read-only connection、SQLite 初始化、事务、校验、checkpoint |
| `src/netconsole/backend/electron_runtime.py:249-324` | Backend 启动 stage、listener、`build_app`、server ready |
| `src/netconsole/backend/api/main.py:388-681,2430-2559` | create_app、active site DB、Ground runtime 构造 |
| `apps/desktop_electron/src/main/index.ts:326,668-738,1531-1566` | Electron startup profile、Backend ready、Renderer milestones |
| `apps/desktop_electron/src/main/startup-timeline.ts:72-74` | 现有 startup summary 字段 |
| `src/netconsole/services/ground_unattended/quick_ping.py:330-400,898-920,1209-1278` | Quick Ping startup cleanup/restore、manifest scan、500 内存窗口 |
| `src/netconsole/services/ground_unattended/supervisor.py:105-176,257-267` | Ground 构造期 AP Identity index 与后台 start 边界 |
| `src/netconsole/services/mesh_catalog_index_service.py:21-166` | MESH catalog rebuild 和 source/detail stats 扫描 |
| `src/netconsole/services/rail_transit/mesh_analysis_query_service.py:454-463` | 首次 MESH query 调度 catalog backfill |
| `src/netconsole/services/online_mr/query_service.py:174-211` | Online MR 全目录 metadata 读取后 Python 分页 |
| `src/netconsole/services/online_mr_session_store.py:117-156` | Online MR session metadata/目录枚举 |
| `src/netconsole/repositories/ground_probe_facts.py`、`src/netconsole/core/storage/lldp_incidents.py` | registry 对照发现的运行时表 |

## 既有报告证据

| 报告 | 用途 |
| --- | --- |
| `docs/CHANGELOG.md:82-86` | HZL9/HZL10 暖缓存启动各 5 次、HZL10 P50 5.12s、Phase 2 16.40s |
| `docs/storage/STORAGE_ARCHITECTURE.md` | authority、UNKNOWN_PROTECT、Ground/MESH/Online MR 分层原则 |
| `docs/storage/DATA_LAYOUT.md` | 数据根和局点文件布局、禁止第二业务根 |
| `docs/investigations/local-dev-hardening-20261115/GROUND_SQL_DEEP_PROFILE.md` | synthetic SQL 60 次画像和 P95 |
| `docs/rail-transit/ground-unattended/GROUND_HEARTBEAT_PHASE2_1_PERFORMANCE_REPORT.md` | 隔离回环 100/400/800 IP 运行期 P50/P95/max |
| `docs/rail-transit/ground-unattended/STORAGE_V2_REPORT_FACTS.md` | HZL10 副本分层容量、SQLite page/table 统计、离线回放 |
| `docs/storage/STORAGE_IO_BASELINE.md`、`STORAGE_IO_FIX_REPORT.md` | Raw/Parser spool、SQLite 事务和 write amplification 设计事实 |

## 本轮执行命令与结果

| 命令 | 结果 |
| --- | --- |
| `git -C D:\study\NetConsole-Workspace\NetConsole rev-parse --show-toplevel` | 旧版仓库顶层确认；未操作父级 D:\study Git |
| `git --no-optional-locks status --short --branch` | `main...github/main`，工作树干净 |
| `python -m scripts.check_workspace_layout` | `FAIL`；既有 `.pytest_cache`、未纳管 worktree 目录和外部 worktree 等，未清理 |
| `python -m scripts.quality.check_repository_root_layout` | `PASS` |
| `python -m scripts.architecture.check_storage_registry` | `FAIL`，15 findings，0 waived |
| `.venv/Scripts/python.exe -m pytest -q tests/architecture/test_storage_registry_language_guards.py tests/test_p7_schema_startup_authority.py` | `49 passed in 10.69s` |

## 安全边界与未执行项

- 未读取、未修改 NetConsole-Next。
- 未访问或扫描 `D:\NetConsoleData`、`D:\NetConsoleData-dev` 当前物理内容。
- 未连接设备、未使用真实凭据、未执行 Electron 正式启动、未创建完整真实数据副本。
- 未执行 SQLite `integrity_check`、`dbstat`、`EXPLAIN QUERY PLAN`、WAL checkpoint、retention、archive、migration、delete 或 compact。
- 未创建 Git Commit，未 Push；用户明确要求本次审计不提交。

## 证据等级

| 等级 | 含义 |
| --- | --- |
| A | 本轮源码/配置/命令直接观察到 |
| B | 旧版仓库内既有隔离测试或历史报告，可复核但非本轮复测 |
| C | 基于静态机制的风险推断，需要下一轮测量确认 |

本目录报告中的启动瓶颈排序主要为 A+C；性能数字主要为 B。没有把 C 写成已测量事实。

