# 设备任务中心验收

**PARTIAL · 2026-11-30**。AC 配置收集从正式任务接口运行到实际导出文件，任务详情、失败设备重试和多格式导出另有隔离回归覆盖。

| 操作 | 证据 | 验收 |
| --- | --- | --- |
| 创建、选择类型与目标、参数校验、后台执行 | REAL_LAB_VM。向 `/api/device-operations/tasks` 提交 AC 配置收集，任务 `device-task-2390c8a014394eab9230fad27eab2153` 在 8418 ms 完成，设备结果 SUCCESS | PASS |
| 查询详情、逐设备结果与导出 | REAL_LAB_VM。导出任务 `device-task-export-e4c1ddaa3e9c4352a80d90dfded19257`，下载 6966 字节，SHA-256 为 `8809d2857860c29e978c14af206e2270c692ab64164dc1d96207b21fc8a2e016` | PASS |
| 定时、进度、混合成功/失败、按设备和批量重试、取消、跨局点查询隔离 | INTEGRATION_TEST。`test_device_task_center.py` 通过 API 提交任务，调用注册的 worker，保存结果后筛选失败目标。重试单独生成 ID 并关联原任务，覆盖资源争用、已取消任务和过时 Site。任务历史及日志另有 `test_job_center_web_api.py`、`test_task_center_multisite_routing.py` 和 JobCenterView 测试 | PASS（自动化） |
| 配置、诊断、光衰、LLDP、自定义参数采集 | 配置复用快照服务。光衰通过设备、接口及 collect_run_uuid 查询结果。LLDP 解析邻居。诊断和自定义采集共用受限的只读命令执行路径。实机任务 ID 仅覆盖本表注明的配置任务 | PARTIAL |
| 配置下发 | 现有 `config_generate` 只生成审阅文本。任务中心尚无满足设备授权、写入前后差异和恢复验证的通用下发执行器 | NOT VERIFIED |
| 原生交互 | 本轮 AC 配置采集与附件下载使用产品 API。原生文件选择、失败重试至原生另存的连贯操作仍待验收 | NOT VERIFIED |

设备任务 API 的 `lifecycle` 和执行结果弹框按已有事实显示业务阶段。已建立的定时计划返回 CREATED，提交新执行返回 QUEUED，活动执行为 RUNNING，带 retry_of_task_id 的活动重试为 RETRYING。成功、部分成功、失败和已取消分别为 SUCCEEDED、PARTIAL_SUCCESS、FAILED、CANCELLED。调度层继续记录停止请求和进程退出情况。旧历史缺少结果、或所有设备均跳过时，详情保留原业务信息与空阶段，不显示成功。

本轮修复诊断、版本、自定义采集和 LLDP 将设备拒绝查询误计为成功的问题。存储逐条脱敏回显和失败命令。有效结果与失败并存时记录部分成功，LLDP 使用成功的回显解析邻居。详情对话框在切换任务或局点后忽略旧重试请求的回调。Fixture 覆盖权限拒绝、双条 LLDP 拒绝及诊断部分失败。与 eNMS 的 Run/Result 分层对照，单设备失败与调度完成各有对应证据。

本轮未迁移数据库。结果写入原 tasks.db，旧结果读取沿用现有字段，新增的 LLDP 命令明细为可选字段。主要消费者为设备结果弹框、Task Center、CSV/JSON/XLSX 导出和设备失败重试。共享 Task/Job 路径按 L3 记录，最终主线 consumer gate 单列于阶段总报告。

实机证据位于 Workspace 的 `test-data/NetConsole/phase582-real-lab/archive.json`。
