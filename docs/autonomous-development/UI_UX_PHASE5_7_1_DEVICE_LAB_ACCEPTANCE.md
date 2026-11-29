# Phase 5.7.1 实验设备验收

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| AC SSH | PASS | 产品连接测试成功。产品交互传输两次认证、会话关闭和重连成功。启动 shell 后先唤出提示符，随后版本、时钟、接口概要和 AP 列表各用一次回车成功返回 |
| AC Console 授权操作 | PASS | 读取 AP 列表后进入系统视图和 `probe` 视图，执行授权命令返回探针视图提示符；AP 随后接受 Telnet。开启前未取得 AP Console 状态读数，运行态按可能存在未保存变化记录 |
| SW SSH | BLOCKED | TCP 22 可达，产品连接测试返回 `auth_failed`，产品交互传输返回认证异常。版本、接口、LLDP、真实任务和取消未执行 |
| FIT-AP Telnet | PASS | 产品 Telnet 传输的密码提示、两次成功登录、版本、时钟、多命令和重连通过；两次关闭均释放传输持有的 Socket。首次验证脚本取错了附件字段，核对来源后使用指定凭据复验 |
| 软件故障回归 | PASS | 连接、终端、串口模拟与任务回归共 165 项通过 |
| 实设备任务取消、备用地址和失败设备重试 | NOT VERIFIED | 仍缺少真实 Worker、Socket、备用地址调用和重试证据 |

AC 和 FIT-AP 都报告 Comware 7.1.064 Alpha 7165。AP 回显包含 Telnet NUL，版本及提示符仍可识别。未验证全量 ANSI、中文显示和 GUI 标签关闭。未执行真实 COM 验收，状态 `DEFERRED BY USER`。
