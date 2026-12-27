# 设备任务与命令模板（兼容实现参考）

本目录维护设备只读任务的命令模板使用约定。

> 新 V2 采集必须使用整数身份、Owner/Scheduler 和 Raw/Facts/Current/History 契约；本目录中的旧设备任务/模板参数仅描述兼容服务的边界。总规范见[当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)。

- [H3C Jinja2 命令模板手册](./JINJA2_H3C_COMMAND_TEMPLATE_GUIDE.md)涵盖语法、参数、预览、版本与只读执行边界。

实现入口为 `src/netconsole/services/device_task_service.py` 和任务中心。阶段实测见 `docs/investigations/netconsole-phase7-20261125/`。
