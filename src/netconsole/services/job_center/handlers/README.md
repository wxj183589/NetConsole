# Job Center 领域处理器

本目录按 AC、配置、设备、文件、Mesh、Online MR、Traffic 等领域注册后台 handler，把 JobContext 映射到既有 Application/Domain Service。handler 不应直接被 Router 调用。

`legacy_tasks.py` 不再承载生产任务，仅对旧入口返回明确的退役错误；新增 handler 必须注册、声明能力并覆盖取消/错误/事件测试。修改后运行 Job Registry 与对应领域 Job 测试。
