# 配置下发架构

Stage 4.2 继承 Stage 4.1 的任务与设备模型。产品版本为 1.5.21。

| 层 | 模块与职责 |
| --- | --- |
| 工作台 | DeviceTaskCreateDialog 展示逐设备差异与执行确认。DeviceTaskResultDialog 展示设备结果和恢复状态。 |
| 模板 | CommandTemplateLibrary 解析局点内的模板版本、校验参数并生成命令摘要。 |
| 应用服务 | DeviceTaskApplicationService 解析目标范围、验证模板与预览、创建 Worker 任务并记录结果。 |
| 任务运行时 | TaskApplicationService 和 TaskRepository 保存任务与事件。LocalProcessAdapter 启动 Worker。JobContext 提供测试路径、取消检查和进度回调。 |
| 设备与连接 | DeviceRepository 提供设备档案与凭据。Netmiko 连接层复用项目连接与凭据处理。ComwareConfigAdapter 识别设备、解析配置及写入。 |
| 快照 | 复用配置备份任务，持久化运行配置的快照 ID。配置下发结果关联设备 UUID、预览任务、模板版本、快照和回读结果。 |

~~~mermaid
flowchart LR
    UI[任务工作台] --> App[设备任务应用服务]
    App --> Template[模板版本与参数校验]
    App --> Task[任务存储与 Worker]
    Task --> Snapshot[配置快照]
    Task --> Adapter[Comware 配置适配器]
    Adapter --> Transport[Netmiko SSH 连接]
    Transport --> Device[隔离虚拟交换机]
    Task --> UI
~~~

模板预览先渲染 CLI。设备预览只读取当前运行态并生成差异。执行任务消费已确认的模板摘要和固定设备集合，写入前重核基线。命令回执和运行配置回读分别记录。批次结果保留每台设备的状态。

设备的完整运行配置通过现有快照存储。任务结果只记录受管字段、摘要和关联 ID。其他厂商的适配器契约、统一能力注册和专用配置审计页面待实现。
