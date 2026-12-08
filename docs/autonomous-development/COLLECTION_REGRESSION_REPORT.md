# 1.5.24 采集回归结果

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
