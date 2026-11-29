# SFTP 验收

**PARTIAL · 2026-11-30**。两台实验设备通过既有 Site SSH 路由和文件传输服务完成读写往返。断点、取消、重试、历史和原生存盘交接另外在隔离运行中验证。

| 场景 | 证据 | 验收 |
| --- | --- | --- |
| AC | REAL_LAB_VM。根目录 11 项，测试目录内上传、改名、下载、核对 SHA-256 并删除测试文件和目录均成功 | PASS |
| SW | REAL_LAB_VM。根目录 16 项，完成与 AC 相同的文件往返。两台返回的 SHA-256 均为 `90680bfa3623b1f2ea3fa1db469d9ca7340b6e02c6c8a31516a81ed611db43a3` | PASS |
| FIT-AP | REAL_LAB_VM。通过 Telnet 登录并读取设备目录，22/TCP 返回 SSH-2.0-Comware-7.1.064。缺少该 AP 的 SSH 账号，SFTP 认证与子系统仍待验证 | NOT VERIFIED |
| 双面板、本地文件、上传下载、批量、目录操作 | INTEGRATION_TEST。回环 Paramiko SFTP 测试读写真实字节，验证本地已有文件的冲突处理、目录清单与递归传输。Renderer 组件覆盖文件管理和终端 SFTP 面板 | PASS（回环及组件） |
| 进度、取消、暂停、断线恢复、历史 | FIXTURE / INTEGRATION_TEST。`test_terminal_sftp.py` 验证等待中取消、任务中心取消、校验断点、失效连接的重新创建、重启后的历史与受管结果 | PASS（自动化） |
| 实机传输中断、多文件取消、原生操作 | 真实设备上的人为链路中断、原生上传选择器和整个故障恢复交互尚无本轮连续验收证据 | NOT VERIFIED |

本轮修复设备文件名与内部断点日志重名导致下载失败的问题。新的下载独立分配断点位置，旧任务的断点仍由原登记位置恢复。回环用例通过正常下载接口下载名为 `checkpoint.identity.json` 的文件，校验输出名称和全部字节。

短读场景另由 `test_sftp_resume_short_reads.py` 覆盖。首次下载、断点校验及最终 SHA-256 比对允许远端每次返回较少字节，坏前缀、校验提前结束及同长度内容变化继续拒绝发布。专项五个用例与受管下载、回环断点组合回归共 45 项通过。

真实设备从 `SftpConnectionService.create` 经现有 relay 选择策略创建连接。回环测试通过 `TerminalSftpManager` 运行，Renderer 和 Electron 的传输窗口、拖放与原生桥另有定向测试。正常直连实验 VM 的结果没有验证远程跳板机实际转发。

现场操作及临时目录清理结果可在 Workspace 的 `test-data/NetConsole/phase582-real-lab/sftp.json` 复核。产品仓库只保留本页结论和回归用例。
