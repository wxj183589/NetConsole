# 杭州地面无人值守运行验收

历史读回 PASS。安装版首次和独立重启均读到杭 9 有 3 次运行、3 份归档、10 列车，杭 10 有 21 列车、运行与归档均为零。本机证据目录为 Workspace 下的 `test-data/NetConsole/v124-install-rehearsal-20261208/staging/installed-acceptance/`。`phase2-explicit/acceptance.json` 和 `phase2-restarted/acceptance.json` 分别记录首次指定快照读回和独立进程重启读回。

隔离回归覆盖 Heartbeat 历史回放、Syslog 字段校验、会话契约及原始尾段，共 43 项通过。定向入口为 `tests/test_ground_unattended_heartbeat_playback.py`、`tests/test_ground_unattended_syslog_field_validation.py`、`tests/test_online_mr_task_session_contract.py`、`tests/test_online_mr_web_raw_tail.py`。现场在线、离线、切换和断网恢复为 NOT VERIFIED，现场内网不可达条件由用户确认。
