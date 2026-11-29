# eNMS 任务编排与设备结果

固定提交 `2e6042ba`。Service 保存定义，Run 表示一次调度，Result 关联具体执行和设备；ServiceLog 与 ServiceReport 单列。可从同一次运行观察不同设备的结果。[Service、Run、Result 与日志](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/models/automation.py)

## 从设备选择到失败重试

1. Runner 先识别被跳过的对象，再分派实际目标并保存设备结果。Workflow 接收父执行、按优先级取出待运行服务，并对成功和失败目标选择出边。循环内检查停止标志和最大执行次数。NetConsole 可以直接从原任务的失败设备集合构建重试，保留原事件、成功设备和各次尝试。[设备分派](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/runner.py) · [Workflow.job](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/models/services/workflow/workflow.py)
2. 备份模型将连接、认证、读取超时分开，读取结果交给 configuration transaction；失败返回错误。配置下发另有服务。NetConsole 的档案采集、诊断采集、配置写入各有不同权限、输入、回显与终态判据。[备份实现](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/models/services/configuration_management/netmiko_backup.py) · [配置写入](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/models/services/configuration/netmiko_configuration.py)
3. 自动化结果视图和工作流图的事件处理分别维护。任务详情应能从整体计数下钻到目标和日志；一个成功子项不足以判整批成功。[自动化详情](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/static/js/automation.js) · [画布交互](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/static/js/workflowBuilder.js)

Flask 提供路由，SQLAlchemy 承载设备库存和服务模型。依赖表包含 APScheduler、Dramatiq、Redis 和 Netmiko。工作流节点的邻接表达执行依赖，设备物理邻居仍需来自采集记录。NetConsole 使用现有 Job Center、SSH Relay 和 H3C 解析器，避免另建调度平台。[路由](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/server.py) · [库存](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/models/inventory.py) · [依赖](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/build/requirements/requirements.txt) · [调度设置](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/setup/scheduler.json)

实际交付按设备失败明细、重试尝试和导出的证据判定。[任务中心验收](TASK_CENTER_ACCEPTANCE.md)
