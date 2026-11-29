# Phase 5.7 开源参考

本轮源码审计沿用项目已引入的 Netmiko、Paramiko 和 pySerial 连接实现，并基于本地依赖行为及现有 API 设计故障测试。没有新增第三方依赖，也没有复制第三方源码。

| 项目 | 用途 | 本轮采用方式 | 新增依赖/源码复制 |
| --- | --- | --- | --- |
| Netmiko | 网络设备 SSH/Telnet CLI 连接 | 复用项目现有连接目标、会话和异常分类封装 | 否/否 |
| Paramiko | SSH transport 与异常分类 | 复用 Netmiko 依赖中的认证异常识别 | 否/否 |
| pySerial | COM 端口打开、读写和 loopback | 复用项目已锁定的 pySerial 3.5 实现 | 否/否 |

Phase 5.7 没有记录本地安装包精确版本、各项目许可证复核或对 Netmiko、Paramiko、pySerial 上游仓库的逐项版本代码对比，因此这不是完整开源尽调。没有复制第三方源码。
