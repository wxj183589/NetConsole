# 杭 10采集验收

安装态历史读取 PASS。设备 76 台，AC/AP 资源 948 项，有可读 AP 侧光功率的资源 947 项。无人值守历史显示 21 列车、0 次运行和 0 份归档。本机证据目录为 Workspace 下的 `test-data/NetConsole/v124-install-rehearsal-20261208/staging/installed-acceptance/`。`phase2-explicit/acceptance.json` 和 `phase2-restarted/acceptance.json` 分别记录首次指定快照读回和独立进程重启读回。

现场采集 BLOCKED。当前只有历史资料。AC 重采、FIT-AP 在线变化、交换机 LLDP 变化、双侧光衰新值、SNMP 分 OID 响应、Comware V5 现场兼容与主备切换均为 NOT VERIFIED。可重放的历史 AC 数据见 [历史回放](MR_HISTORY_REPLAY_ACCEPTANCE.md)，凭据待办见 [补录清单](SNMP_CREDENTIAL_RECOVERY.md)。
