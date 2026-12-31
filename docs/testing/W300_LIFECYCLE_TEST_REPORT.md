# W300｜采集生命周期异常恢复测试报告

| 项目 | 值 |
|---|---|
| 基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w298-w300-test-hardening` |
| 生产代码修改 | 0 |
| 新增测试代码 | 0；现有主线测试已覆盖本轮目标，避免重复重型 Product 场景 |
| 当前状态 | PARTIAL；测试资产可直接执行，当前环境未运行 pytest/Windows |

## 1. 现有测试资产与覆盖

### Product/模拟子进程层

`tests/test_v2_native_three_source_pause.py` 在最新主线中参数化 `pause=True/False`，使用隔离 Product child、UDP Syslog、Quick Ping/Heartbeat fixture 和 SQLite 四库快照。它已经断言：

- `STOP_REQUESTED` 与 staged `REVOKED` 的 journal 连续性。
- 暂停恢复为 `PAUSED`，显式停止恢复为 `STOPPED`，两者不能混淆。
- writer kill 后新 `launch_id` 冷启动。
- Tasks、Sessions、Collection Admissions、History Facts、Current 和 Raw 文件保持原身份/哈希。
- 恢复后的新轮次产生新 evidence，不重复旧 receipt。

`tests/test_v2_resident_mixed_syslog_probe_recovery_gap.py` 进一步覆盖：

- closed writer 与 interrupted writer。
- Quick Ping/Heartbeat/Syslog 缺失 evidence。
- stage 重复、截断、错误 stop reason、未知 writer。
- cold resume、cold revoke 和未激活 claim 不得隐藏既有历史。

### 受控 Windows/进程资源层

`tests/test_v2_product_cross_source_managed_drain.py` 已包含：

- 单源停止不误伤独立 Probe/交换机/Syslog。
- 排空中断、缺 Raw/Facts/dispatch proof、`DRAIN_UNCONFIRMED`/终态保护。
- writer 强退后的冷启动、重复启动拒绝和旧 task identity 不重复派发。
- Syslog TCP/UDP 重绑定、SSH lease 重取和 Raw hash 连续性。
- `windows_control` 原生控制测试、Windows process job、fping child、Socket 和 handle 证据。
- `test_real_fping_and_sockets_after_mixed_writer_exit` 的真实 Windows fping/Socket 释放场景。

`tests/test_v2_persistent_collection_tasks.py` 覆盖任务终态、Raw receipt、History 索引、锁冲突、drain retry 和失败证据保护。

## 2. 为什么本轮不再新增 W300 重型测试

当前主线已有测试已经直接覆盖 W300 的八类要求。再复制一个相同的 Product child/Windows control 场景只会增加执行时间和维护面，不能增加验收能力。因此 W300 本次独立提交为报告与执行清单，不修改生产代码，也不删除或放宽任何 Windows skip。

## 3. 分层验收边界

| 层级 | 可执行资产 | 能证明 | 不能证明 |
|---|---|---|---|
| 模拟子进程 | resident recovery / collection task tests | 状态机、journal、任务和证据保护 | Windows Job、真实 Electron、现场网络 |
| 隔离 Product child | native pause、cross-source managed drain | Product API、多源证据、冷启动逻辑 | 正式打包 Electron 的进程树 |
| Windows native control | `windows_control`、native fping/socket tests | writer exit、Socket、Job、句柄和重绑定 | 真实设备协议兼容 |
| Electron 实际运行 | 需 ROG 在 Windows 执行 | 正式 Main/Backend/Renderer 的异常退出与恢复 | 本 Linux worktree 不能替代 |
| 现场 | 需真实设备/G1 数据 | 真实采集协议、设备端异常和长稳 | 合成 fixture 不能替代 |

## 4. 当前验证结果

- 源码/测试结构核对：VERIFIED。
- 新增 W298/W299 测试语法检查：可由 `py_compile` 验证；pytest 未执行。
- W300 pytest：BLOCKED，当前 Cloud Python 缺少 pytest。
- Windows native control：NOT VERIFIED。
- Electron 实际运行、Socket/句柄、真实设备和长稳：NOT VERIFIED。

## 5. ROG 执行入口

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_v2_native_three_source_pause.py `
  tests\test_v2_product_cross_source_managed_drain.py `
  tests\test_v2_resident_mixed_syslog_probe_recovery_gap.py `
  tests\test_v2_persistent_collection_tasks.py
```

Windows 环境必须保留原有 `windows_control` 和 `skipif(os.name != "nt")`，并把 skipped、failed、environment-blocked 分开记录。
