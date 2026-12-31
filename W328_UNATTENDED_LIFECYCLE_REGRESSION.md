# W328-04｜W327 无人值守生命周期回归

状态：**BLOCKED**（本轮无法执行 Python pytest、Electron 或 Windows；源码和测试资产仅作为证据，不升级为通过）

## 1. 测试环境

- worktree 基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- `.venv`：不存在
- `venv`：不存在
- `apps/desktop_electron/node_modules`：不存在
- `apps/desktop_renderer/node_modules`：不存在
- `python -m pytest --version`：失败，环境提示 `No module named pytest`
- `python -m scripts.check_workspace_layout`：**PASS**，`WORKSPACE_LAYOUT_CHECK=PASS`
- 本轮没有安装全局依赖、创建新 venv、修改依赖声明或删除 skip。

## 2. 当前主线与候选提交差异

当前 `nc-v2=9d2...` 不包含：

- `tests/test_v2_product_close_failure.py`
- B215/B216 提案文档

这些文件在指定候选 `3ace...` 中存在。候选 close-failure 测试本身要求 Windows native Product CONTROL，且以 `skipif(os.name != 'nt')` 保护；在当前 Linux 环境不能执行，也不能将文件存在写成通过。

## 3. 生命周期回归矩阵

| 场景 | 源码位置 | 测试资产 | 本轮状态 |
|---|---|---|---|
| 正常停止 | `v2_persistent_catalog.py:1265-1317`、child probe | `tests/test_v2_product_runtime_syslog.py` 多个 stop/close case | **BLOCKED** |
| 显式停止 | resident journal `STOP_REQUESTED`/`REVOKED` | `tests/test_v2_native_three_source_pause.py` pause/explicit-stop 参数化 | **BLOCKED** |
| 异常停止 | `v2_product_abrupt_writer_recovery.py:15-110` | `tests/test_v2_product_cross_source_managed_drain.py` writer/process failure | **BLOCKED** |
| SSH 排空 | `v2_persistent_collection_admission.py`、Catalog pending probe | `tests/test_v2_collection_scheduler.py`、product drain tests | **BLOCKED** |
| `DRAIN_UNCONFIRMED` | Catalog probe `3822-3942` | pause/forced writer exit tests | **BLOCKED** |
| 资源释放 | `ProductRuntimeSyslog.shutdown_resources_released`、child `probe_owned_shutdown` | syslog runtime tests | **NOT VERIFIED**：没有实际 socket/handle 证据 |
| 原任务恢复 | resident plan `RECOVERY_CLAIM`、generation/launch/cycle | `test_saved_syslog_only_plan_resumes_after_product_catalog_restart` 等 | **BLOCKED** |
| 新进程冷启动 | child startup/recovery path | native pause/syslog restart tests | **NOT VERIFIED**：没有新 Electron/Windows 进程 |
| 重复启动 | scheduler dedupe、resident plan identity | scheduler tests、runtime resident tests | **BLOCKED** |
| 多 Owner 竞争 | Catalog owner locks/scheduler admission | cross-source managed drain tests | **BLOCKED** |
| Raw-only 失败恢复 | `CollectionEngine` Raw-first、failure gating | collection engine/product syslog tests | **BLOCKED** |
| History 终态一致性 | Tasks/History close proof and receipt paths | product runtime/history tests | **BLOCKED** |

## 4. 现有代码判断

源码区分了以下状态，方向正确但未被本轮执行：

- `STOP_REQUESTED` 与 `REVOKED` 不同；
- `DRAIN_UNCONFIRMED` 不等于停止成功；
- `shutdown_resources_released` 不等于 Raw 已封存；
- Writer exit 需要 PID + creation stamp + child enumeration；
- Recovery 需要新的 launch/cycle，不能复活旧代次；
- Raw-first 失败可保留 Raw-only，不能以失败覆盖有效 Current。

## 5. 现有成果集成口径

| 成果 | 当前主线判断 |
|---|---|
| A187 | 当前 HEAD 含等价的 staged three-source explicit-stop recovery；本轮未执行，不升级为 PASS |
| F199 | 与当前主线 patch-equivalent；本轮未执行 |
| A188/A189/B214/C192/C193/D194/E211/F200 | 远端候选分支/提交存在，但未证明进入当前 `origin/nc-v2`；不作为当前主线回归通过证据 |

## 6. 回归阻塞与解锁条件

### 阻塞

1. Python pytest 未安装；不能直接执行现有 pytest 资产。
2. Electron 依赖未安装；不能执行真实宿主测试。
3. 当前环境为 Linux；不能替代 Windows native CONTROL、socket、process、handle 和强退测试。
4. 当前远端主线未包含候选 A189 close-failure test。

### 解锁条件

1. ROG 在其正式测试环境使用项目锁定依赖执行 pytest；
2. 在 Windows Electron 上运行 close-failure、dual TCP/UDP、writer exit、drain timeout、cold restart；
3. 输出 Tasks/Session/Generation/Raw receipt/Facts/Current/History 对账和进程/socket/handle 记录；
4. 明确候选提交是否进入正式 `nc-v2`，再做增量复核。

## 7. 结论

W327 生命周期代码与测试资产仍可作为回归候选，但当前证据状态是 **BLOCKED**，不是 PASS。没有实际 pytest、Electron、Windows 执行结果，不宣称正常停止、异常恢复、资源释放或冷启动恢复通过。
