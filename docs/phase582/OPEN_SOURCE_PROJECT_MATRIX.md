# Phase 5.8.2 开源项目源码对照

本轮取得 109 个固定版本的实现、页面、清单与许可证文件。九个 GitHub 项目加上 OpenWISP 的 monitoring 子项目，共十棵完整 Git 文件树，下载的 Git 文件均已核对 blob ID。FileZilla 指定的 GNOME 仓库返回 404，改用官方 SVN 修订 r11687。界面交互结论来自模板、原生窗体及事件处理代码。本次没有启动上游应用。NetConsole UI 和设备实测见各业务报告。[FileZilla 官方 SVN 的失败队列实现](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/src/interface/queueview_failed.cpp)

## 技术栈、数据、连接与队列

| 项目 / 版本 | 目录、前后端与数据库模型 | 设备适配、队列及后台调度 |
| --- | --- | --- |
| eNMS 2e6042ba | static/js 与 Flask，models 中的 SQLAlchemy Device、Service、Run、Result | ConnectionService 派发 Netmiko 等服务，Runner 分设备处理，另有调度设置。[深读](ENMS_DEEP_RESEARCH.md) |
| NetBox 04bdbf46 | Django 模板、DRF、PostgreSQL；DCIM、IPAM、extras、core 模型分域 | 队列和调度用于后台 Job；已核对的 Device 对象表示资产，由外部采集器提供现场观测。[深读](NETBOX_DEEP_RESEARCH.md) |
| LibreNMS 3c658c30 | Blade 展示，Laravel/PHP 模型及独立时序存储 | SNMP 和 OS 数据源按发现、模块及 poller group 分派，设备级任务防重复排队。[深读](LIBRENMS_DEEP_RESEARCH.md) |
| rConfig bdf09d46 | Vue 页面、Laravel API 与 Config/Device 数据模型 | 即时下载 Job 与 Console Kernel 定时任务独立，专门服务计算版本及差异。[配置比较](CONFIG_BACKUP_RESEARCH.md) |
| Oxidized 9ca3bc45 | Ruby 核心，输入、型号、输出分层；Git 模式保存历史。Web 属于配套包 | Node 与 worker/jobs 管理设备采集，SSH 等输入适配模型；API 消费指定版本。[配置比较](CONFIG_BACKUP_RESEARCH.md) |
| Netdisco dc0ddcac | Dancer Web、Perl 后端、DBIx::Class/PostgreSQL；Node、DevicePort、DevicePortVlan 等 | SNMP reader、Discover/Macsuck/Arpnip workers 分工，Queue API 管理后台作业。[发现与归属](NETWORK_DISCOVERY_RESEARCH.md) |
| OpenWISP 674532f8 / 1f86a123 | Django Admin 与 API；controller 管设备、组和目标配置，monitoring 管观测 | Celery 连接任务执行、限制时长及写回状态，监控任务独立。[无线管理](NETWORK_DISCOVERY_RESEARCH.md) |
| WinSCP ae30304a | Windows 原生 C++/VCL，forms、windows 和 core 分层；已读队列由对象管理 | SFTP 文件系统适配，独立队列工作项和并行传输，队列视图与执行分开。[队列](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/core/Queue.cpp) · [视图控制](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/windows/QueueController.cpp) |
| FileZilla r11687 | wxWidgets/C++，interface 与 engine 分层；SQLite 分存服务器、文件和两侧目录 | SFTP engine 维护分段读写偏移，失败视图可重排已选或全部失败项。[数据库](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/src/interface/queue_storage.cpp) · [传输机](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/src/engine/sftp/filetransfer.cpp) |
| Cyberduck 635d2bf2 | Maven 多模块 Java 核心、native GUI bindings；TransferCollection 使用序列化历史 | SFTPSession 使用 SSHJ，TransferQueue 调配传输，ResumeFilter 根据协议和本地副本决定恢复方式。[持久化](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/core/src/main/java/ch/cyberduck/core/TransferCollection.java) · [队列](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/core/src/main/java/ch/cyberduck/core/transfer/TransferQueue.java) · [会话](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/ssh/src/main/java/ch/cyberduck/core/sftp/SFTPSession.java) |

## 配置历史、拓扑、MAC 与操作界面

| 项目 | 配置备份、差异及审计 | 拓扑 / LLDP 与 MAC | 操作面及可复用决策 |
| --- | --- | --- | --- |
| eNMS | 设备备份服务将命令结果交给配置事务，结果和日志有 ID | 设备和链路有库存模型，工作流图表达业务执行顺序 | Flask 页面、工作流画布及结果查看。沿用 NetConsole 领域执行器，采用设备级结果 |
| NetBox | ObjectChange 有前后状态；现场配置快照由外部链路提供 | 管理接口、MAC、Cable、VLAN 关系；静态登记与现场 LLDP 分开 | 设备详情和 API 用同一对象键。采用站内端点和资料变更语义 |
| LibreNMS | 传感器时序、事件与关系表有各自粒度；本次未审阅外部备份集成 | 发现邻居、FDB、ARP、端口关联分模块 | 健康页展示按设备分组的指标。保留最后有效值及失败来源。[邻居发现](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Discovery/Neighbors/NeighborFinder.php) |
| rConfig | 规范化文本、hash、排除项和版本结果 | 审阅的备份路径输入为已知设备，无 MAC/LLDP 归属判决 | 双配置查询与差异查看。核验同设备、同类型快照比较 |
| Oxidized | Git 版本读取与限定节点路径的比较 | Comware 型号采集输出，核心 Git 接口不产生 MAC/LLDP 判决 | 取版本接口设计；独立 Web 运行态未验证 |
| Netdisco | 发现记录及时间保留关系变化；此处未用作配置归档 | 二层 FDB、三层 ARP、邻居与端口分别取证 | 设备邻居页与 Queue API。用证据支持首次自动归属 |
| OpenWISP | 配置对象、推送作业与状态可分别追踪 | 分组及监控对象不能代替 H3C AC 真实 AP 成员表；组织另有拓扑组件，范围外 | Django 管理页、REST 路由。维护分组和观测来源 |
| WinSCP | 文件操作、传输进度与队列。设备配置版本属于上层业务 | 客户端管理文件，LLDP 和 MAC 不属于文件适配器输入 | 双侧窗格保存各自视图，支持同步浏览；传输状态随工作项显示。[双面板](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/forms/ScpCommander.cpp) · [协议实现](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/core/SftpFileSystem.cpp) |
| FileZilla | 队列历史与冲突处理，不构成设备档案的版本树 | 文件传输引擎不解析物理拓扑或 MAC | 失败列表可选中重试，冲突决策走异步请求。[重试交互](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/src/interface/queueview_failed.cpp) · [冲突交互](https://svn.filezilla-project.org/svn/!svn/bc/11687/FileZilla3/trunk/src/interface/asyncrequestqueue.cpp) |
| Cyberduck | 已传项目保存恢复状态；下载时可用服务器 checksum 校验 | 会话按文件协议与路径工作，LLDP 和 MAC 属于外部资产域 | 对同大小文件先检查可用 checksum，无 checksum 则可按大小略过；NetConsole 保留已有完整 SHA-256 策略。[下载恢复](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/core/src/main/java/ch/cyberduck/core/transfer/download/ResumeFilter.java) |

WinSCP、FileZilla、Cyberduck 均提供独立协议层和后台传输，桌面队列所需的本地 API 不需要复制为 NetConsole 的网络服务。SCP、目录同步、远程编辑及属性操作与远端协议能力相关。本阶段只沿用已有 SSH Relay，并检查 SFTP 断点前缀和完整文件校验面对不等长读取分块时的行为。文件大小相等仅是初筛条件。[SFTP 验收](SFTP_ACCEPTANCE.md)

各项目的许可证证据、第三方依赖与分发范围见[许可证清点](OPEN_SOURCE_LICENSE_AUDIT.md)。

## 可复查的操作入口

- rConfig 的配置搜索 API 通过请求参数筛选已采集配置，SSHConnectionManager 独立负责连接和命令输出。对 NetConsole 档案的离线查询无需再次连接设备。[配置搜索](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Http/Controllers/Api/ConfigSearchController.php) · [连接适配](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Http/Controllers/Connections/SSHConnectionManager.php)
- Netdisco 的 PostgreSQL JobQueue 提供待执行项查询；设备列表上出现一条命令不能证明该设备已返回结果。[JobQueue](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/JobQueue/PostgreSQL.pm)
- WinSCP 的 SynchronizeController 管理开始、停止和目录变更通知；Cyberduck Windows TransferController 管理传输窗口与应用退出。这两个点对应 NetConsole 的目录同步生命周期和关闭窗口时的在途任务处置。[目录同步](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/windows/SynchronizeController.cpp) · [Windows 传输窗口](https://github.com/iterate-ch/cyberduck/blob/635d2bf2812d6344b25fb4af976b16f706ee75fc/windows/src/main/csharp/ch/cyberduck/ui/controller/TransferController.cs)
