# W296–W297｜ROG Action Items

| 项目 | 值 |
|---|---|
| 基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w296-w297-contracts` |
| 本轮代码修改 | 0；仅验收契约、矩阵和测试缺口文档 |
| 当前综合状态 | PARTIAL |
| nc-v2 集成状态 | NOT VERIFIED；本分支尚未合入主线 |

以下任务按“能直接创建 issue/branch/验收用例”的粒度编写。它们不要求 CW 修改 Scheduler、Owner、CollectionEngine、四库事务或公共 Schema。

## 1. P0：先冻结验收语义

| ID | 任务 | 责任 | 源码/范围 | 完成条件 |
|---|---|---|---|---|
| ROG-296-TIME-01 | 冻结 MR/MESH/WMESH 时间字段合同 | ROG + Dot | `wmesh_event_parser.py`、`syslog_runtime.py`、`online_mr_diagnosis_parser.py`、`query_service.py` | 明确 `device_time`、`receive_time`、`event_time`、source/quality、offset 的含义；明确超阈值设备时间是否回退；写入正式规范和 API 期望 |
| ROG-296-TIME-02 | 实现跨来源 timeline 的统一排序/分页验收 | ROG | `src/netconsole/services/online_mr/query_service.py` 的 timeline/分页路径 | T-06/T-08 三来源交错、稳定 tie-break、重复 cursor 无重复/遗漏；保存回归结果和返回样本 |
| ROG-296-TIME-03 | 对齐 Ground WMESH 的时间窗口 | ROG | `ground_unattended_repository.py`、`monitoring.py`、`raw_query.py` | 列表/监控/Raw 明确 event window 或 receive window；响应保留双时间；同一 fixture 的结果一致 |
| ROG-296-TIME-04 | 增加跨平台时区 parity | ROG | `mesh_log_parser.py`、Online MR time evidence | 同一带时区/无时区样本在批准的 Windows/Linux 时区下有相同且可解释 epoch；无时区协议解释写入 manifest |
| ROG-296-FIT-01 | 建立 FIT-AP G1 身份样本 | Dot + ROG | AC/FIT-AP Raw/解析入口，禁止改 V1 数据 | 样本含同设备 DHCP、不同设备同 IP、换机、退役、位置接管；包含脱敏原文、source/device/address/时间戳、SHA256 |
| ROG-296-FIT-02 | 执行身份/地址四库对账 | ROG | `v2_persistent_fit_ap_discovery.py`、`v2_persistent_management_address.py`、resource history | 对每个 G1 observation 断言整数 `device_id`、`address_id` 周期、MAC/serial、replacement edge、Raw receipt、Facts/Current/History；IP 永远不是身份 |

## 2. P1：补齐自动化 Product 合同

| ID | 任务 | 责任 | 建议测试资产 | 完成条件 |
|---|---|---|---|---|
| ROG-297-TIME-01 | 时间偏差矩阵 | ROG | 扩展 `test_d31_online_mr_late_raw.py`、Ground Syslog 测试 | 5/30/60s 正负偏差、缺字段、质量、event source、Raw 保留和 Current 保护都有断言 |
| ROG-297-TIME-02 | 时间接口分页回归 | ROG | `test_online_mr_query_service.py`、`test_ground_unattended_timeline_v2.py` 或新 Product test | 同时间 tie-break、跨来源 merge、cursor/offset 前进一致；不能只测单一来源 |
| ROG-297-FIT-01 | 地址复用和缺 predecessor | ROG | 新 Product test，参考 `test_v2_fit_ap_retired_dhcp_replay.py` | 两个整数设备共享同一 IP 的时序不合并；缺 predecessor 进入 unknown/conflict，不创建猜测 History |
| ROG-297-FIT-02 | 退役后采集保护 | ROG | 扩展 `test_v2_fit_ap_assignment.py`/resource tests | retired device 不再被新任务选择；旧 Raw/Facts/Current/History 可读；新设备只继承位置元数据 |
| ROG-297-LIFE-01 | 统一生命周期结果矩阵 | ROG | `test_v2_persistent_collection_tasks.py`、Product drain tests | L-01–L-05/L-10 对每源断言 Task terminal、Raw receipt、Facts/Current/History、失败文案和资源状态 |
| ROG-297-LIFE-02 | 三源 staged stop/recovery | ROG | 最新 `test_v2_native_three_source_pause.py`、`test_v2_resident_mixed_syslog_probe_recovery_gap.py` | 在 `STOP_REQUESTED`、stage、REVOKED、writer exit 处验证：不重复 dispatch、不丢 Raw、正确 PAUSED/STOPPED/DRAIN_UNCONFIRMED；结果绑定 9d2b351 或更新基线 |
| ROG-297-LIFE-03 | 单源失败、其他源继续 | ROG | `test_v2_product_cross_source_managed_drain.py` | 让一个 source 失败，其他 source 完成；全局 Current 不被失败覆盖；UI/History 明确 partial/failed/unknown |

## 3. P1：Windows/真实 Product 验收

| ID | 任务 | 责任 | 适用场景 | 必须保存的证据 |
|---|---|---|---|---|
| ROG-297-WIN-01 | 运行 Windows pytest 定向集合 | ROG | W296 matrix 全部可执行项 | `.venv` 安装日志、pytest stdout、Python/Node/Electron/Backend build ID、失败/跳过清单 |
| ROG-297-WIN-02 | 正式 Electron 强退与冷启动 | ROG | L-07/L-08/L-11 | 正式打包/开发 Product 入口、launch_id、进程树、Socket、文件句柄、appData 路径、重启后的 plan/task/raw/history 对账 |
| ROG-297-WIN-03 | 资源释放 | ROG | L-03/L-04/L-05/L-09 | 停止前后子进程、Socket、句柄、scheduler slots、Raw writer 计数；排空超时必须是 `DRAIN_UNCONFIRMED` 或批准的等价状态 |
| ROG-297-WIN-04 | 多源并发预算 | ROG | Syslog + Quick Ping + Heartbeat + finite SSH | 记录 admission/预算、实际进程和 Socket；证明单源停止不误伤其他源 |
| ROG-297-FIELD-01 | Golden/现场分级 | Dot + ROG | MR/MESH、Syslog、AC/FIT-AP、交换机/LLDP、Quick Ping/Heartbeat | G0 合成、G1 脱敏真实、G2 现场分别标记；未核证样本不得写入 Golden Expected |

## 4. P2：环境与持续门禁

| ID | 任务 | 责任 | 处理 |
|---|---|---|---|
| ROG-297-ENV-01 | 固定项目 pytest 入口 | ROG | CI 继续使用 Python 3.13.9 + `pip install -c constraints.txt -r requirements-dev.txt`；本地使用 `.venv\Scripts\python.exe -m pytest`，禁止全局 pytest |
| ROG-297-ENV-02 | 为 W296 增加 CI 选择性 job | ROG | 在 Windows CI 对时间、身份、生命周期目标执行并上传 junit/log/evidence；失败和 skip 不得被隐藏 |
| ROG-297-DOC-01 | 将本契约链接进测试基线 | ROG | `docs/testing/BASELINE.md`、产品验收文档引用 W296/W297；发布门禁列出 CODE/TEST/PRODUCT/WINDOWS/FIELD 层级 |
| ROG-297-DOC-02 | 记录公共契约决策 | ROG | 对超阈值 Online MR 时间、特殊 listener 是否属于 shared budget、失败终态枚举形成可审查决策记录 |

## 5. 推荐拆分顺序

```text
G1 样本/时间策略冻结
        ↓
时间分页 + FIT-AP 身份 Product tests
        ↓
生命周期/停止/恢复 Product tests
        ↓
Windows Electron + 进程/Socket/句柄证据
        ↓
Golden/现场分级与正式验收门禁
```

不能把 Linux 单元测试、Mock native child 或合成 fixture 的通过结果替代 Windows/现场层；各层必须在报告中分别标记 `VERIFIED`、`PARTIAL`、`NOT VERIFIED` 或 `BLOCKED`。

## 6. 本轮交接结论

- W296 契约：**PARTIAL**。场景和失败判定已可直接拆分，Online MR 时间策略和现场协议仍需 ROG/Dot 决策。
- W297 覆盖审计：**PARTIAL/BLOCKED**。测试源码已核对；当前工作区缺 pytest，未执行任何 pytest。
- 生产代码修改：**NONE**。
- 需要 ROG：优先执行 ROG-296-TIME-01、ROG-296-FIT-01、ROG-297-LIFE-02，再安排 Windows。
