# W298–W300｜ROG 集成与执行清单

## 1. 集成信息

| 项目 | 值 |
|---|---|
| 基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w298-w300-test-hardening` |
| W298 commit | `08b0cfdeb` |
| W299 commit | `a6c2b8f9a` |
| W300/报告 commit | final branch HEAD; exact SHA is recorded in the delivery message |
| 集成状态 | PUSHED 后仍需 ROG cherry-pick/合并；INTEGRATED NOT VERIFIED |

推荐按顺序集成：W298 → W299 → W300 报告。三个提交不修改生产代码、API、四库契约或 V1 数据。

## 2. Windows 环境准备

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c constraints.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
pnpm --dir apps\desktop_renderer install --frozen-lockfile
pnpm --dir apps\desktop_electron install --frozen-lockfile
```

使用隔离 `NETCONSOLE_DATA_ROOT`，不得连接 V1 数据库或正式用户数据。

## 3. 执行顺序

### W298

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_w298_cross_source_time_contract.py `
  tests\test_online_mr_query_service.py `
  tests\test_ground_unattended_timeline_v2.py `
  tests\test_ground_unattended_history_query.py `
  tests\test_ground_unattended_monitoring.py
```

证据：每页 event ID、`local_time/device_time/received_at`、cursor/offset、SQLite/Raw fixture SHA。然后用固定 Windows/Linux 时区分别运行一次。

### W299

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_w299_fit_ap_product_identity_contract.py `
  tests\test_v2_product_fit_ap_discovery.py `
  tests\test_v2_fit_ap_retired_dhcp_replay.py `
  tests\test_v2_persistent_fit_ap_resources.py
```

Windows 原生补充：

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short tests\test_v2_fit_ap_dhcp_publication_recovery.py
```

证据：`device_id/address_id`、地址周期、replacement edge、四库快照、Raw receipt SHA、旧/新设备位置元数据。

### W300

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_v2_native_three_source_pause.py `
  tests\test_v2_product_cross_source_managed_drain.py `
  tests\test_v2_resident_mixed_syslog_probe_recovery_gap.py `
  tests\test_v2_persistent_collection_tasks.py
```

必须另外保留 Windows 原生测试的证据：

- `test_real_fping_and_sockets_after_mixed_writer_exit`：fping 子进程、process job、TCP/UDP Socket、文件句柄和重新绑定。
- `test_native_three_source_pause_stage_survives_writer_kill`：pause/explicit-stop 分别验证。
- `test_pause_pending_survives_forced_writer_exit_without_redispatch`：暂停后强退和不重复派发。

再执行正式 Electron 强退/重启，记录 Backend/Renderer build ID、launch ID、进程树、Socket、句柄、Raw/Tasks/History 对账。测试文件中的 subprocess 不得被描述为 Electron 实际运行。

## 4. 失败判据

- 时间轴出现跨源乱序、跨页重复/遗漏或双时间字段丢失：W298 FAIL。
- 同 IP 第二设备合并、四库被拒绝操作污染、缺 predecessor 仍生成 replacement：W299 FAIL。
- pause 显示为 STOPPED、显式 stop 显示为 PAUSED、writer exit 后重复派发、Raw 丢失、Socket/句柄不能释放：W300 FAIL。
- pytest 缺失、Windows 测试被 skip、Electron/现场未执行：分别记录 BLOCKED/SKIPPED/NOT VERIFIED，不得记 PASS。

## 5. 交接状态字段

ROG 合并后请在执行记录中分别填写：

```text
PUSHED: <branch>/<sha>
INTEGRATED: <nc-v2 sha or NOT VERIFIED>
PYTEST: PASS|FAIL|BLOCKED|NOT RUN
WINDOWS_NATIVE: VERIFIED|NOT VERIFIED|BLOCKED
ELECTRON_RUNTIME: VERIFIED|NOT VERIFIED|BLOCKED
FIELD/GOLDEN: VERIFIED|NOT VERIFIED|BLOCKED
```
