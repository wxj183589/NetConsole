# 上游源码及许可证清点

本轮研究使用固定版本的实现与许可证，决策为借鉴设计并在现有产品内实现。七份报告中使用源码链接与技术概括。此表记录仓库级证据；若以后随产品分发某个文件或依赖，需另按该文件、版本、依赖树和分发方式核对授权。

| 项目 | 根许可证文本 | 依赖 / 单独条款及本阶段用途 |
| --- | --- | --- |
| eNMS | [GPL v3 文本](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/LICENSE.txt) | Flask、SQLAlchemy、Netmiko、Dramatiq。取设备级结果与工作流设计。[依赖](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/build/requirements/requirements.txt) |
| NetBox | [Apache 2.0](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/LICENSE.txt) | Django 系生态。取组织关系和变更记录设计。[依赖](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/base_requirements.txt) |
| LibreNMS | [GPL v3 与第三方例外说明](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LICENSE.txt) | Laravel/PHP。取采集时间、传感器与调度职责区分。[Composer 清单](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/composer.json) |
| rConfig | [GPL v3 文本](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/LICENSE.txt) | Laravel 和 Vue。取比较有效版本的顺序。[后端清单](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/composer.json) · [前端清单](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/package.json) |
| Oxidized | [Apache 2.0](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/LICENSE) | Ruby、Net::SSH、Rugged。取按设备读取历史及差异的接口。[依赖](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/oxidized.gemspec) |
| Netdisco | [BSD 3-Clause](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/LICENSE.md) | SNMP::Info、DBIx::Class、PostgreSQL 驱动。取端口与地址分层。[依赖](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/Build.PL) |
| OpenWISP | [Controller GPL v3 文本](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/LICENSE) · [Monitoring GPL v3 文本](https://github.com/openwisp/openwisp-monitoring/blob/1f86a1235ab17927ad6b3362b6797f8f974cdf9e/LICENSE) | 分别核对实际选用的两个项目。取管理分组与设备观测拆分。[依赖](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/setup.py) |
| WinSCP | [GPL v3 文本与图标独立条款](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/license.txt) | 取传输队列和双栏职责。图标和附带组件须分别审查。[SFTP 适配](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/core/SftpFileSystem.cpp) |
| FileZilla | [GPL v3 文本](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/COPYING) | wxWidgets、libfilezilla、SQLite。取失败队列单项重试。[构建依赖](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/configure.ac) |
| Cyberduck | [GPL v3 文本](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/LICENSE.txt) | Maven 多模块及 SSH 协议库。取可续传能力与校验区分。[SSH 模块依赖](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/ssh/pom.xml) |

本轮审阅的行为改动限于本项目的 SFTP 分块读取逻辑，第三方运行时、UI 素材和协议源码的新增分发数量均为 0。
