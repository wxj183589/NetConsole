# Job Center 服务

本目录实现后台 Job 的模型、注册表、运行器、查询、取消、事件和 Worker/进程协议。设备、采集、Traffic 等长耗时任务必须通过这里或明确的兼容边界执行。

主要入口为 `job_registry.py`、`job_runner.py`、`task_application_service.py` 和 `worker_protocol.py`；V2 正式任务必须从 Job Registry 进入，`legacy_tasks.py` 仅拒绝已退役的旧入口，不承载生产任务实现。修改生命周期时运行 Job Center、Web API 和取消测试。

## 用途与边界

本目录实现后台 Job 的模型、注册、运行、查询、取消、事件和 Worker/进程协议；它承载长耗时 IO/CPU/网络，不让 Router/Vue 阻塞。

## 主要入口

`job_registry.py` 注册 handler，`job_runner.py`/`runtime/task_runtime.py` 执行，`task_application_service.py` 提供应用调用，`handlers/` 按领域提供实现。

## 依赖关系

Job Center 由 Application/API 调用，依赖 Service、Repository、LocalProcessAdapter、Export/Agent/Traffic handler；旧任务分发入口已退役，新增能力不得回接 `legacy_tasks.py`。

## 数据与状态

任务快照和事件写入每局点 `tasks.db`。Worker 以 `ensure_ascii=True` 的 ASCII JSON bytes 传递进度，Backend strict 增量解码；非法协议或当前事件中的 U+FFFD 受控失败且不持久化损坏文本。SQLite connection 不跨进程共享，敏感 bootstrap 不进入日志。

## 测试与修改

修改生命周期、状态、取消、重试、事件或注册能力时运行 Job Center、Web API、Worker、领域 handler 和依赖层测试。

## 生成与清理

Worker/进程临时目录、事件日志和取消资源由 JobContext/PathResolver 清理；正式报告交给 Export Process，强停/失败不得删除原始证据。

## 相关文档

参见 [Job Center](../../../../docs/job-center/README.md)、[后台任务策略](../../../../docs/job-center/BACKGROUND_TASK_POLICY.md) 和 `handlers/README.md`。
