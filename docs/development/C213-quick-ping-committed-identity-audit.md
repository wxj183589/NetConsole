# C213 Quick Ping committed identity 边界

## 基线与范围

- 基线：本地 main 与 github/main 均为 `aafa7571598e048d09d30173c016da904bdd0038`。
- 分支：`codex-C/C213-typed-current-identity`。独占工作树，不修改正式数据、Schema、FIT writer、D204 或 AC event。
- 生产修改仅 `src/netconsole/repositories/v2_persistent_quick_ping_facts.py`：读取 Tasks 前以现有 `require_id` 验证 task_id/session_id。
- 新增 `tests/test_v2_quick_ping_committed_identity.py`，复用实际合成四库、持久 Raw 和发布 proof 夹具；不启动网络进程。

## 已确认缺口与边界

原 `_read_quick_ping_target` 在正整数校验前查询 SQLite。bool、float、字符串会先进入 SQL，超 SQLite 范围 int 会抛 OverflowError；后置 AdmittedQuickPing 已拒绝非整数，因此本变更不宣称修复了数据泄露或错读成功。最小修复把现有身份契约前置到 I/O 之前，统一非法参数为 ValueError。

原实现已在 Facts 读完复核 lease；本次仅补回归，没有重复修改。

## 真实调用链与适用性

- Static：`v2_persistent_quick_ping_admission._current_target_address` 精确关联 address/device/role/source/current generation；typed QuickPingAdmission 与 AdmittedQuickPing 均使用正整数。
- Tasks：专属 admission → sessions → tasks 的明确 task/session 连接；已完成读必须 COMPLETED。来源、generation、device、address、role 与 History 每条 Facts 对照，不按 IP/名称合并。
- Raw → Facts：application `publish_verified_quick_ping_completion` 冷读验证 Raw slots/receipts，经 `_facts_rows` 解析后发布。解析/退出失败不写 Facts；Raw 仍由既有收据保留。
- History：repository `_publish_verified_facts` 比对同 session 的完整已存 rows/proof，拒绝冲突，提交后冷读回核验；之后 `_mark_exact_quick_ping_complete` 校验 shared admission 并完成 Tasks 与 History index。短暂的 History 已提交/Tasks 未终态窗口由原有 bounded retry/recovery 处理，本次未改变。
- 读取消费者：stopped-copy Router `/api/v2/integer/quick-ping/history` → `read_stopped_copy_quick_ping_facts` → `read_completed_quick_ping_facts`；completion evidence 同用该身份边界，供 native completion/recovery、machine transfer、resident execution History 使用。
- Dynamic/Current：该三探针专属 Facts 发布本身不写 Dynamic Current；本次用四库+Raw 全文件快照证明读操作无变更，不把此项当成通用 Current 防覆盖或 FIT/Heartbeat Current 验收。
- batch：该专属读取没有 batch_id 入参；batch origin 全链路不在本次修改或验收范围。

## 验证

执行环境：Windows Python 3.13.9，主仓库 .venv，pytest 9.1.1；conftest 强制 RuntimeMode.TEST 与唯一 Workspace/test-data/NetConsole 运行目录。

- 修复前新回归：14 failed / 2 passed，失败均为 invalid identity reached storage（先前测试字段拼写问题已修正，不作为产品证据）。
- 修复后新回归：最初22 passed；随后补 completion evidence 同一边界覆盖，最终36 passed。覆盖两种 ID 的 bool/float/str/zero/negative/overflow/None，在存储前拒绝；COMPLETED 精确冷读与重复读、stopped-copy alias；租约过期拒绝；非完成终态拒绝；source/generation 漂移拒绝；文件快照无写入。
- 直接消费者组合：`test_v2_persistent_collector_lease.py`、`test_v2_product_quick_ping_history_reopen.py`、`test_v2_product_quick_ping_history_stage.py`、新回归，138 passed / 2 skipped / 5 failed。
- 五项失败全部来自 `test_normal_product_quick_ping_selects_target_allocates_and_reads_durable_run` 的 fresh/peer/interrupted/additive/completion-gap：模拟 WindowsPath 传给原生 `_write_marker_handle`，在 bootstrap.py:573 抛 `ctypes.ArgumentError: argument 1: TypeError: 'WindowsPath' object cannot be interpreted as ctypes.c_void_p`。在未修改基线独占树重跑同五项，5 failed，错误相同。未扩范围修夹具，不能宣称完整套件全绿。
- 追加直接消费者 `test_v2_machine_transfer.py` + `test_v2_product_resident_plan_execution_history.py`：146 passed / 6 failed。六失败为 FIT 光衰路径 `v2_persistent_fit_ap_optical.py:133` 的 `AttributeError: '_IntegerPublicationSite' object has no attribute 'site_schema'`（optical_return_native_receipts 一项、private_runtime_optical_return 三项、peer_incremental_new_fitap 两项）。原始 main 独占基线同六项复跑也是6 failed，错误相同；本切片不修改 FIT，留给该路径负责方。
- Ruff 两文件 PASS；git diff --check PASS；check_change_impact 显示 L2，需合并后正常基线回归。

## 未验证及交付状态

- 无正式 Schema/生产数据变更，无迁移或新增授权依赖。
- 真实 Electron UI、Main/Preload、现场设备、安装包、长稳、全局 Current/generation/batch 所有业务链未验证，不代表 RC1 放行。
- 未经派单人另行授权，不提交、不推送、不建 PR；交付工作树 diff 与此可执行 TEST-only 回归。
