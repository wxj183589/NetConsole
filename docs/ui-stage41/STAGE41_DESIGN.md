# Stage 4.1 设计

产品从 Stage 4 `2d8c7887` 创建专项 Worktree。共享契约涉及 Task/Job、持久化结果、日志、用户文件交互和操作权限。Registry 最低 L3，查询、架构及历史共享路径触及其登记消费者时按完整门禁执行。

- 执行链沿用 DeviceTaskApplicationService、LocalProcessAdapter、Worker、JobContext 和站点 TaskRepository。既有任务和导出消费者继续使用原 API。新增预检摘要为可选字段，确认页发送该字段；存量客户端沿用原提交契约。
- 预检与提交共用设备、分组、组织解析。预检摘要包括局点、任务种类、设备标识和当前资格。Worker 继续复核设备角色及采集参与状态。连接可达和认证由真实执行确认。
- 实验配置使用现有已保存模板、预览任务、结果引用和后续确认任务。运行范围、能力和恢复证据见配置报告。普通与生产运行模式无实验下发入口。
- 历史结果由站点已保存快照和结果引用提供，按实际捕获的 UUID、名称、序列号、MAC 精确查询。缺失身份不推断。排序和过滤先于分页。
- 日志由项目既有脱敏投影读取，通过 Export Worker、Artifact 和选择路径协调器导出。局点变更由 expected_site 与 Renderer 请求代数处理。
- 回归消费者包括 Devices、AC/FIT-AP、Config Collection、File Management、Network Tools、MESH、Online MR、Ground、轨旁 AP、Export、Electron 通知及历史读取。最终整合提交应重新验证。
