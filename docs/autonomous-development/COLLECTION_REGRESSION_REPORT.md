# 1.5.24 采集回归结果

## 阶段 A · AC 契约回归

完整 `tests/test_ac_management.py` 的开工基线为 226 项通过、6 项失败。修订后与 `test_optical_retention.py`、`test_rail_ap_design_repository.py` 一起执行，共 250 项通过，其中 AC 模块 232 项。定向 Ruff 和 `git diff --check` 通过。

- 新建 AC 数据库验证已退役的工程元数据表缺席。同名 FIT-AP 硬件替换通过轨交设计仓储建立正式发布点位与人工关联，再验证两代硬件 UUID、资源历史及 SQLite 重开后的原有设计关联。新硬件需要单独确认关联。
- 四项光衰旧历史用例改为验证双快照合同，覆盖 AP 与交换机独立采集时间、当前与前一有效状态、重复采样、状态变化及 981 台重复刷新后的存储行数。
- 乱序回放复现了 AC 光衰读取表被旧 AP 数据覆盖。修复后，原 AP 端光功率及模块数据保留，具有更新独立采集时间的交换机端仍可推进快照。使用隔离 SQLite 完成回放和重开读回。

## Phase 2 定向复核

本轮采集和无人值守共 10 个定向测试模块、260 项通过，有 1 条 Starlette 测试客户端弃用提示。另运行完整的 `test_ac_management.py` 模块，225 项通过、7 项失败，与本轮开工基线的失败集合一致。综合状态为 `PARTIAL`。

| 失败项 | 当前实现与测试预期的差异 |
| --- | --- |
| `test_ac_tables_are_created` | 测试要求新建 AC 库含旧工程元数据表 `ac_fit_ap_metadata`。 |
| `test_fit_ap_resources_same_name_hardware_replacement_creates_new_identity` | 测试流程访问已移出 AC 模型的 `milestone` 列，触发 SQLite 缺列错误。同名硬件替换的完整断言仍待验证。 |
| `test_fit_ap_optical_history_is_appended_and_sorted` | 测试期望 AP 和交换机各自追加历史，实际读取到空历史。 |
| `test_fit_ap_optical_telemetry_samples_are_retained`、`test_fit_ap_optical_identical_refresh_keeps_successful_samples`、`test_fit_ap_optical_history_power_tolerance_and_status_change` | 旧历史断言分别期望 2、981、2 条样本，实际均为 0。当前策略使用 current/previous 双快照。 |
| `test_neighbor_matcher_matches_sysname_mac_and_rx_power` | 邻居已命中，缺失工程站点返回空字符串，测试要求 `None`。站点空值契约仍需核对。 |

本轮 HCL 在线复测覆盖两个实验虚拟目标的 Fast Ping。实机采集表中的 AC、AP 直连和交换机光衰结果为既有证据。 [本轮无人值守实验结果](./UNATTENDED_COLLECTION_ACCEPTANCE.md)

H3C 设备明确报告光模块缺失时，端口状态保存为 `no_module`，上次有效 RX、TX 和测量时间保留。缺失确认时间记录在 `last_seen_at`，晚到的旧读数无法覆盖缺失状态。H3C 采集服务、光衰保留和设备仓储原有用例共 65 项通过，新增缺失状态与晚到读数用例单独通过。

| 范围 | 结果 | 证据 |
| --- | --- | --- |
| 解析、设备 golden、SNMP、AP 部分失败、心跳时序 | PASS | pytest 共 158 项，覆盖 test_mesh_log_analysis、test_h3c_parsers、test_device_inventory_replay、test_device_snmp、test_fit_ap_optical_partial_success、test_heartbeat_scheduler_timing |
| AC MESH 驻留/任务、可靠 Syslog、心跳恢复 | PASS | 六组定向测试 110 项，详情见 UNATTENDED_COLLECTION_ACCEPTANCE.md |
| HCL AP 管理 | PASS | AC 返回 2 台 FIT-AP，实验 AC 接受远程控制台命令，两台 AP 随后均返回 success |
| AP 收光最新值 | PASS（隔离库） | 独立进程重新打开 SQLite，读出两个 AP 侧最新值。侧别 AP，源 ap_optical_diag，RX 20 |
| AP 光衰旧历史 | 历史证据（旧策略） | 旧策略期间隔离运行曾写入 1 条 sample。当前策略不再为重复采样追加 `optical_history`，既有历史保留 |
| 交换机收光 | PASS（隔离 HCL SQLite 闭环） | H3C S6850 真实只读 CLI 采集 55 个有效 RX，55 个端点写入隔离 SQLite。独立 Python 进程重开后 55/55 RX、TX、接口及采集时间一致，完整性 `ok`、外键违规 0、重复端点 0、原始 CLI 证据存在 |

原始命令 profile、parsers 和 adapters/h3c 与 8ba3edc3 比较无 diff。AC 编排服务的相关差异为按源版本更新身份索引，以及传递交换机端点 ID 和真实采集时间。实验配置操作仅作用于已识别的 HCL AC。

九站候选及 689 个 SQLite 库校验通过。生产部署仍受端到端验收约束。

## 2026-12-08 光衰与 LLDP 双快照模型收口

本节按本轮最终模型覆盖上文历史采样策略。AP 与交换机每个独立端点只保留 `current` 和 `previous` 两个有效状态快照。相同读数仅更新时间，不新增光衰历史；值改变时将原当前值转入 previous。失败采集保留有效快照，不推进成功采集时间。旧 `optical_history` 数据保留为兼容及迁移数据，本轮不删除。交换机端点键使用交换机稳定设备 UUID 与规范化物理接口，且只能按该侧真实采集时间和 RX 写入。

修正了 `list_optical_current(ap_uuid)` 仅按 `ap_identity` 过滤的读回缺陷。交换机端点有独立 `ap_identity`，但仍带有关联 AP 的 UUID，因此查询现在按 `ap_identity OR ap_uuid` 取回，且限定当前局点。交换机侧采样不创建 AP 光衰处置投影。真实交换机端点键为交换机稳定 UUID `6e1fabb7-ca40-439d-a640-79de85858413` 加规范化物理接口，原始 CLI、采集摘要和独立进程读回证据位于 `test-data/NetConsole/v124-synthetic-design/hcl-switch-optical-*`。本轮采集摘要 SHA-256 `6c4502791ce086ed716dff3083d1e10ee0d9fc8721e55e74eb0a14ea3ba8f502`，原始 CLI SHA-256 `9540852dc2c2f5790efe89cde432097fc525c3c60866e7f323fa62bfc11f7501`，读回记录 SHA-256 `ca6105d1f2c26a294a31aaa6af0b1ad588893e8ac7c0af72ae5f21d4c074ff64`。

本轮定向结果：`tests/test_optical_retention.py` 与 `tests/test_device_fact_repository.py` 共 38 项通过。Ruff 对本轮修改文件通过。HCL 真实交换机读回记录 `hcl-switch-optical-restart-readback.json` 确认 55/55 端点一致。交换机 LLDP 的完整发现、消失及恢复由真实 SQLite 定向用例验证，HCL 本轮只读采到的两个邻居未写入此光衰采集数据库，设备态 LLDP 故障处理 UI 和操作闭环仍未验收。未验证不同 H3C 型号/Comware V5 的协议覆盖。本轮未访问生产数据根。

### 集成复测

修复邻居匹配的站点空值契约后，完整 AC 管理模块复测为 226 通过、6 失败。上表列出的旧工程表、旧字段和四项逐采样光衰历史断言仍失败。原有测试断言保留。AP 身份索引、运行态写入可见性和 LLDP 身份专项共 42 项通过。当前连接查询排除了已消失邻居，详情保留其证据。Electron 验收路径记录在 DOMAIN_REFACTOR_TASKS.md。

本轮最终组合复测包含 AC 管理、光衰双快照、杭线候选光衰对账、LLDP 身份及设备详情查询，共 266 项通过。带 UTC 偏移的乱序采样按实际时刻判断，AP 业务行及光衰快照均保留较新值。测试批次之间有交集，数量按批次记录。

## 2026-12-09 杭州两线历史取证

4,469 条旧索引已逐项核对。4,467 份 AC 轮询原始回显离线复算通过，另两条仅有结构化观测。安装态两站指定快照及重启读回 PASS。默认回放排序已在源码修复。现场实时流和车载原始会话仍为 NOT VERIFIED。详见 [逐项审计](../archive/acceptance/2026-12/MR_SESSION_RESTORE_AUDIT.md) 和 [历史回放验收](../release/MR_HISTORY_REPLAY_ACCEPTANCE.md)。
