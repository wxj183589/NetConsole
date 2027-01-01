# D30-ENGINE｜统一采集生命周期定向回归与测试时钟修复
固定源基线：nc-v2 d6042340c5e1164765ee2ff3b2db423ce50831e4。ROG 原生 Windows Python 3.13。独立分支 dot/v2-d30-engine-lifecycle，仅改动现有测试夹具14行及新增回归工具/聚合证据。未修改生产源码或正式Schema/数据，未连接设备，未使用NC-LowIO，未合入主线。
## 实际发现并解除
第一次执行16个明确选定的测试节点（共收集18例）：13 PASS、4 FAIL、1 SKIP，pytest退出1。4个失败发生于 test_v2f_ground_stop_and_archive.py 的共用 _start 初始化，尚未进入预定的延迟停止或冷恢复断言，实际状态 FINALIZING 而非 RUNNING。
源码证据：测试 _legacy_app 固定 supervisor 时钟为当日15:00，而 application_service.start_now（约1856行）用真实系统时间 datetime.now().astimezone() 持久化 scheduled_start_at；supervisor._run_schedule_is_active（约1865行）严格要求 start<=now<end。在本次16点后运行，冻结时钟早于真实开始时间，恢复路径按窗口不活动进入FINALIZING。这不是已证实的生产时钟故障；是现有测试夹具两套时间来源不一致导致的可复现假失败。
修复：在独立工作树同一个测试 fixture 中将 application_service 模块 datetime.now 与既有 supervisor 固定测试时钟对齐；未改生产逻辑、未改断言、未跳过任何失败。四个原失败节点单独复测 4/4 PASS（21.56s）。随后相同16节点整体复测 17 PASS、0 FAIL、1 SKIP；pytest退出0。SKIP 是原有要求 POSIX isolated Raw/run ledger 的生命周期退出测试，Windows 未执行；回归工具仍将任何跳过视为 PARTIAL/NOT VERIFIED 并返回非零，不降低标准。
## 覆盖
现有真实源码与测试夹具：CollectionEngine Raw保全/停后禁止下一命令/压力；Scheduler worker构造回滚、同目标互斥、等待与执行取消、停准入/排空、精确owner保留和释放、Catalog排他barrier、复用job ID防误取消、混合等待；shared Catalog budget跨源停止/全局关闭；Ground managed dual source stop/Raw sealed generation、延迟stop拒绝重开、冷恢复操作终态。
Ground tests use isolated historical Shadow/legacy service fixtures; despite actual code paths do not claim formal native V2 Product owner fully installed. Catalog、Ground、Deep MR scheduler 的唯一生产控制面接管、正式 Windows 首启和退出、现场设备、长稳仍 NOT VERIFIED.
## 复现
```powershell
$env:GIT_OPTIONAL_LOCKS='0'
$env:PYTHONDONTWRITEBYTECODE='1'
py -3.13 -B dot/reports/d30-engine/D30_engine_lifecycle.py
```
此 runner 核对精确基线和唯一允许的测试夹具补丁归一化 LF SHA，拒绝其它生产/测试变化；使用现有16个节点，不重复全部测试套件。完整 pytest.log、JUnit XML及summary留在 Dot 独立VLAB报告目录，公开仅聚合结果和哈希（before/after.json）。原始失败证据保留，不伪造通过。ROG 可审查后独立集成小范围测试夹具修复，或仅复用runner；不建议整体合并任何旧候选。
