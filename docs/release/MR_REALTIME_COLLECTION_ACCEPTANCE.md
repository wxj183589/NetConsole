# 车载 MR 实时采集验收

状态 NOT VERIFIED。两站安装版近期车载会话和 MESH 分析会话均为零，未收到可验证的现场实时数据。本机证据目录为 Workspace 下的 `test-data/NetConsole/v124-install-rehearsal-20261208/staging/installed-acceptance/`。`phase2-explicit/acceptance.json` 和 `phase2-restarted/acceptance.json` 分别记录首次指定快照读回和独立进程重启读回。

离线测试覆盖会话身份冲突、任务终态、显式启动后防重、会话样本索引重建和原始尾段。执行入口见 `tests/test_online_mr_task_session_contract.py`、`tests/test_online_mr_collection.py` 及 `tests/test_online_mr_web_raw_tail.py`。多车辆现场并行、异常断线、分段生成、持续负荷与新会话重启回放仍需现场流量。历史 AC 观测明细见 [历史回放报告](MR_HISTORY_REPLAY_ACCEPTANCE.md)。
