# 杭州历史回放验收

AC 原始数据离线重放 PASS。逐段比较本端 AP 名、对端名称、两端 MAC、链路状态、RSSI、收发包计数，保留重复行的数量。杭 9 重解析 2,315 条，杭 10 重解析 1,999,008 条，4,467 段均与正式 SQLite 一致。每段文件解码、解析及对比耗时 P50/P95/P99 分别为 0.67/1.64/3.66 ms 和 5.03/7.01/7.87 ms。计时不含获取数据库参照行的时间。原始测量见 `test-data/NetConsole/v124-hangzhou-final/phase2-streamed-replay.json`。

安装版按快照读取历史详情与原始尾段 PASS。杭 9 快照 74 返回 51 条链路、原文共 326 行。杭 10 快照 4393 返回 266 条链路、原文共 856 行。本机证据目录为 Workspace 下的 `test-data/NetConsole/v124-install-rehearsal-20261208/staging/installed-acceptance/`。`phase2-explicit/acceptance.json` 和 `phase2-restarted/acceptance.json` 分别记录首次指定快照读回和独立进程重启读回。

默认回放 PARTIAL。安装版按入库 ID 倒序，杭 10 默认选中十月的 4397，十一月的 4393 才是采样时间最新的一次。首次默认路径失败记录在同目录 `phase2-first/acceptance.json`。源码调整近期分页和默认详情排序，并在原始文件缺失时提供结构化引用。隔离回归验证晚导入与原始文件缺失；正式安装版仍使用构建 61f00928。独立车载会话按车辆、MR、日期筛选及原始段回放缺少对应历史原件，NOT VERIFIED。
