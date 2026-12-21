# NC-V2-V1-REGRESSION-AUDIT-001 — V1 十三项缺陷在 V2 中的状态判定

基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297` 对照 `main@4d2b03bef19eaa476711da0f7b3634a4dbea523f`。判定口径：以正式产品调用链为准（TEST 隔离能力不计为正式关闭）。

| # | V1 缺陷 | V2 状态 | 证据（文件:行 / Finding） | 判定依据 |
|---|---|---|---|---|
| F01 | Raw 捕获 O(N²) / 全量扫描 | **仍存在（高风险）** | `services/raw_capture.py:285-330`、493-536（NC-AUD-020）；`quick_ping.py:844/860`（NC-AUD-017） | 每次保存全树扫描，锁内串行 |
| F02 | FIT-AP 整批驻留内存 | 部分缓解 | `device_task_service.py:765-815`（NC-AUD-026） | 在途有界，整批仍驻留 |
| F03 | Raw 重复扫描与重复校验 | **仍存在（高风险）** | `raw_capture.py:285-330`（NC-AUD-020）；`archive_service.py:620/663/689` | 单次保存 2–3 次全树扫描 + 逐文件 SHA |
| F04 | 多层线程池无全局预算 | **未修复** | `v2_collection_engine.py:167-213`；`local_process_adapter.py:189`（NC-AUD-010） | 实例级信号量 ≠ 全局预算 |
| F05 | 每 AP 高频事件与 DB 写 | 部分缓解 | `task_application_service.py:1121-1140`（NC-AUD-021）；`task_repository.py:298` | 30s 采样仅同 payload 命中 |
| F06 | WS 引发 REST 全量刷新 | **仍存在** | `tasks.ts:390-465`（NC-AUD-023） | 300ms 防抖后仍全量 listTasks |
| F07 | WS 重连传完整任务结果 | **仍存在（旧路径）** | `task_router.py:45/112/114/125`（NC-AUD-022） | 快照 ≤200 个含完整 result |
| F08 | FIT-AP N+1 查询 | 部分缓解（形态变化） | `device_task_service.py:765-815`（NC-AUD-026） | 全量内存投影替代逐 AP SQL（E2） |
| F09 | 取消后不停 | 待逐链确认（E2） | `netmiko_connection.py:1298-1385`（NC-AUD-016） | 取消传播未覆盖连接阶段 |
| F10 | 归档重复压缩与校验 | **仍存在（高风险）** | `archive_service.py:620/663/689` | 清单与打包双遍遍历 + 逐文件 SHA，锁内 |
| F11 | Heartbeat/Ping 锁内回调存储 | 部分缓解 | `quick_ping.py:768-790`（NC-AUD-017） | 仍有锁内 DB 预留 |
| F12 | 并发参数语义不一致 | **仍存在** | NC-AUD-010/016 | 并发 2 / 20（64·128）/ 超时 5·8·8 与 30/120s 多轨 |
| F13 | 任务结果重复解压/解析/校验 | 双路径分叉 | `task_repository.py:1127-1158`（NC-AUD-022）；新 `query_service` 已修 | 旧路径逐行解压验哈希，blob 行绕过缓存 |

汇总：正式链关闭 0 项；仍存在/未修复 7 项（F01/F03/F04/F06/F07/F10/F12）；部分缓解 5 项（F02/F05/F08/F11/F13）；待确认 1 项（F09）。根因与修复路径见同目录各专项（NC-AUD-010/016/017/020/021/022/023/026）与 `NC-V2-ARENA-REMEDIATION-PLAN.md`。功能测试通过不覆盖规模/锁粒度维度，不支持「已修复」判定。
