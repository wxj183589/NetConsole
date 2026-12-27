# V2 接管缺口清单

> 本文件是 V1 退役前的缺口治理记录，不是当前 V2 运行规范。缺口状态必须结合最新代码、测试和现场证据更新；当前四库、整数身份、Owner/Scheduler、Raw/Facts/Current/History 和 Electron 边界以[当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)为准。

## 使用范围

本清单基于 nc-v2@a9d33cfcc8be1f9c65230b7ce406b3c040973e4f、冻结 github/main@3c4c23fd2、当前源码和已核实数据根建立。它记录阻碍 V1 退役的真实产品缺口与未验证边界，不把分支治理、提交数量或单元测试数量当作业务完成度。

## P0 缺口

| 编号 | 缺口 | 责任通道 | 代码证据 | 完成条件 | 当前状态 |
| --- | --- | --- | --- | --- | --- |
| P0-01 | Timeline 与多源历史统一回放 | E | src/netconsole/core/v2_history_index_scope.py；src/netconsole/services/online_mr_*；src/netconsole/services/mesh_* | 同一时间轴关联 Heartbeat、Quick Ping、Syslog、MESH、MR、AP 接入、车辆和异常，并追溯 Raw | OPEN |
| P0-02 | 车辆管理和车辆通信质量正式产品闭环 | E | src/netconsole/services/vehicle_*；vehicle_mr_offline_excel_report.py | 车辆整数身份、AP 区间、统计口径、导出和原始证据形成 Electron 到数据库闭环 | OPEN |
| P0-03 | 所有成熟采集源接入统一 Owner/Scheduler | A/C/F | src/netconsole/core/v2_collection_engine.py；src/netconsole/core/v2_collection_scheduler.py；各业务 job/service | 每个长期采集源均有 Owner、Tasks、Raw、Current/History、停止、恢复和归档链路 | PARTIAL |
| P0-04 | 四库跨域一致性验收 | B | src/netconsole/core/v2_integer_identity.py；src/netconsole/services/history_store.py；src/netconsole/storage/v2_* | 设备、任务、批次、Raw、Facts、Current、History 在页面和导出中保持同一整数身份 | PARTIAL |
| P0-05 | AC/FIT-AP 真实采集和接入事件 | C | src/netconsole/services/fit_ap_*；tests/test_fit_ap_* | 真实 AC、主备地址、AP 发现、光衰、接入事件和历史在 Windows 上完成验证 | PARTIAL |
| P0-06 | 交换机、LLDP、轨旁 AP 和光衰真实闭环 | F | src/netconsole/services/switch_lldp_v2.py；src/netconsole/services/trackside_ap_* | 真实设备身份、端口、LLDP、双侧光衰和全站批量操作一致 | PARTIAL |
| P0-07 | History/Raw 全业务消费者闭环 | B/E | src/netconsole/services/raw_capture.py；src/netconsole/services/history_export_service.py | 失败、取消、重试和恢复结果保留 Raw，并可在正式入口查询、回放和导出 | PARTIAL |
| P0-08 | Electron 正式入口覆盖成熟业务 | D/E/F | apps/desktop_electron；apps/desktop_renderer/src/views | 设备、采集、任务、历史、诊断、导出、MR/MESH 通过正式 Electron 入口可用 | PARTIAL |
| P0-09 | Windows 实机与安装升级 | RC/D | apps/desktop_electron；scripts/packaging | Portable、NSIS、首次安装、升级、卸载和用户数据保护完成验证 | NOT VERIFIED |
| P0-10 | V1 历史数据受控读取和未来导入边界 | B/RC | scripts/storage/build_v1_v2_history_import_plan.py；tests/storage/test_build_v1_v2_history_import_plan.py | 来源身份、目标整数身份和可重复导入计划可审查，当前不执行批量导入 | PARTIAL |

## P1 验收缺口

- 低配置 Windows 启动、局点切换、历史查询、原始落地和导出性能基线。
- 72 小时及更长时间的无人值守、采集、历史查询和后台归档长稳。
- 网络中断、设备超时、数据库锁冲突、异常退出、系统重启、磁盘不足、任务取消和停止归档恢复。
- 重复采集、重复导入、跨局点污染、失败结果覆盖 Current 和残留连接的验证。
- V2 调用链已经替代的 V1 旧实现识别、迁移和回归。

## 当前最高优先级

1. 先完成 P0-01、P0-02、P0-03 和 P0-04 的生产调用链。
2. 同步推进 P0-05、P0-06 和 P0-07 的真实设备与证据闭环。
3. 完成 P0-08、P0-09 后再评估 V1 停止日常使用的条件。
4. P0-10 保持接口和来源身份准备，不把批量导入作为当前研发门禁。
