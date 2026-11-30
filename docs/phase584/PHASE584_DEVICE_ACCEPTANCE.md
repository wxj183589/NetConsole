# Phase 5.8.4 设备、任务与文件验收

2026-11-30。设备专项基线为 `480fa720`，分支为 `codex-A/phase584-devices`。总体状态为 **PARTIAL**。

## 实现与定向回归

设备任务按实际查询顺序保存命令回显。同一命令重复执行时，每次结果均可在结果详情中查阅。会话在后续查询中断时，保留已收到的回显，标记中断命令与尚未执行的命令，并将可解析的部分数据交回既有处理流程。设备异常文本沿用任务输出脱敏。任务取消继续沿用原有传播路径。

- `src/netconsole/services/device_task_service.py` 修改设备采集结果归集。
- `tests/test_device_task_center.py` 覆盖重复命令、会话异常以及未执行的后续命令。
- Python 定向回归共 119 项通过，涵盖设备任务、配置采集 Web API、文件管理。Ruff 和 Git 差异检查通过。真实 Electron 原生另存和性能测试在本专项中未运行。

## 本轮真实设备

通过源码产品 API 和后台工作进程，在独立 TEST 根中登记三台实验设备并执行只读采集。三个配置采集任务和快照比较任务均为 `COMPLETED`。每台均生成运行配置、保存配置与差异快照，ZIP 包成员完整并通过 CRC 检查。

| 设备与协议 | 采集任务 | 比较任务 | 导出证据 |
| --- | --- | --- | --- |
| LAB-AC，SSH | `config-web-9917c143d1e0458eb00a222fff9aed8e` | `config-web-6a984e9a846e4103854671ac4a2f93ec` | 2852 字节，SHA-256 前缀 `ef372379172d` |
| LAB-SW，SSH | `config-web-9c19615ee6464cd8860645680e54ed4b` | `config-web-b7284af2f16245618fa479c48ff6a739` | 2934 字节，SHA-256 前缀 `00e01585e715` |
| LAB-FIT-AP，Telnet | `config-web-284c10ba5b974fd6b82ccafcfd31c7b9` | `config-web-06028cb56d6747f0b33664a84541b6d3` | 2602 字节，SHA-256 前缀 `949a2d8079a4` |

AC 与 SW 的运行和保存配置 SHA-256 分别一致。FIT-AP 两份配置的 SHA-256 不同，已通过比较任务和差异 ZIP 保留本次差异。AC 设备任务 `device-task-b6cf1c90a8334e94abf0ddb10396d2f0` 返回 `SUCCESS`，后台状态为 `COMPLETED`，任务导出 6966 字节，SHA-256 前缀 `d67429bb5dc5`。

同轮以只读模式通过产品 SFTP 连接服务验证 AC 和 SW 的根目录可列出，分别返回 11 和 16 项。FIT-AP 的 TCP 22 返回 `SSH-2.0-Comware-7.1.064`，到达 SSH 传输层。Phase 5.8.2 的 AC 和 SW SFTP 上传、重命名、下载和删除结果属于历史验收。

任务证据位于 `D:\study\NetConsole-Workspace\test-data\NetConsole\phase584-device-lab`，其中 `archive.json` 记录任务、完整 SHA-256 和文件大小，`sftp-read-only.json` 记录连接层验收。原始配置归档及任务运行库保存在该 TEST 根，因包含真实实验设备配置及运行数据，仅作为本地验收证据保留。

## 遗留验收

| 项目 | 状态 | 缺少的验证条件 |
| --- | --- | --- |
| FIT-AP SSH/SFTP 认证与文件传输 | BLOCKED | 需要已有授权的 FIT-AP SSH/SFTP 账号及允许读取的路径。现有 Telnet 验收覆盖只读配置采集。 |
| 双 AC 迁移与迁移后重新采集 | BLOCKED | 当前仅有一台在验收范围内的 AC。需要第二台获授权的实验 AC、明确迁移对象、变更窗口及可执行的回退方案。 |
| 配置下发、设备端保存和回滚 | BLOCKED | 当前 `config_generate` 提供配置预览。后续验收需要受控写入入口、逐设备备份与恢复契约，以及明确授权的可撤销实验变更。 |
| 本轮 SFTP 写入与 Electron 原生另存 | NOT RUN | 本轮 SFTP 验证限于 AC 和 SW 的目录读取。Electron 原生对话框需要单独桌面验收。 |
| 串口 COM | NOT RUN | 依本轮范围延期。 |

## 数据安全与技能

Production、真实开发数据、既有原始归档及实验设备配置的写入次数均为 0。测试仅在隔离根创建本轮最小登记及验收证据。

- `netconsole-config-collection-skill` 用于运行、保存、比较与导出验证。
- `netconsole-device-files-skill` 用于只读 SFTP 和协议能力分级。
- `netconsole-job-center-skill` 用于任务状态、部分回显和结果导出验证。
- `netconsole-ac-management-skill` 用于单 AC 验收、真实设备边界与双 AC 阻断判定。
- `netconsole-change-review-skill` 用于修改影响核对。本次代码影响为 L2。
