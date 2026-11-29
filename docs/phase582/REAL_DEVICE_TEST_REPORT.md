# 三台实验设备验证

2026-11-30，REAL_LAB_VM。范围为授权实验网段的 AC、SW 和 FIT-AP。认证凭据仅传给本地连接程序。配置、任务与原始回显存放在 Workspace 隔离测试根 `test-data/NetConsole/phase582-real-lab`。

| 设备 | 端点 | 握手与采集 | 文件能力 |
| --- | --- | --- | --- |
| AC | 192.168.56.2:22 | SSH 密码认证首次成功，提示符 `<AC1>`。H3C WX5540H-HCL，Comware 7.1.064 Alpha 7165，1 台已连接 AP。 | 通过产品 SFTP 服务读取根目录 11 项，临时目录及文件操作完成。 |
| SW | 192.168.56.3:22 | SSH 密码认证首次成功，提示符 `<sw1>`。H3C S6850，Comware 7.1.070 Alpha 7170。GE1/0/1 的 LLDP 邻居为 AC1。 | SFTP 根目录 16 项，临时目录及文件操作完成。 |
| FIT-AP | 192.168.56.4:23 | Telnet 认证和独立复连成功，提示符 `<4c48-cb6e-0400>`。读取版本、配置、LLDP、接口诊断和 `dir`。AC 上已有可用远程登录能力，未重复配置。 | Telnet 返回 `Directory of flash:`。端口 22 实际返回 `SSH-2.0-Comware-7.1.064`。未提供 AP 的 SSH 身份，SFTP 子系统未验证。 |

两台 SSH 设备协商 rsa 主机密钥和 aes128-ctr。文件操作均经 `SftpConnectionService` 生成的站点连接，远程新建本次唯一命名目录，上传、重命名、下载并逐字节比较，随后按路径删除新文件和目录。两份下载 SHA-256 均为 `90680bfa3623b1f2ea3fa1db469d9ca7340b6e02c6c8a31516a81ed611db43a3`。

原始 AC 分组查询 `display wlan ap-group all` 返回 `Incomplete command`。设备 CLI 帮助显示可省略参数，随后执行 `display wlan ap-group` 取得一个组和一条成员记录。正式业务入口使用有目标身份校验的 AP 详细采集，获取到相同分组。AC、SW、FIT-AP 配置采集与差异导出细节见 [设备档案](DEVICE_ARCHIVE_ACCEPTANCE.md)。配置下发、跨 AC 迁移、设备重启及现场操作员验收待验证。

机器可读证据包括 `protocol.json`、`ap.json`、`sftp.json`、`archive.json` 和 `wireless-detail.json`。本轮 `PRODUCTION_DATA_MODIFIED=0`、`DEV_REAL_DATA_MODIFIED=0`、`DATABASES_REMOVED=0`。
