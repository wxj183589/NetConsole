# AP 解析与设计兼容基线

基线提交 3d09057f。无线侧用 ac_fit_ap_resources 记录 AC 与 AP 资源。fit_ap_resource_identity.py 的 coalesce_fit_ap_resource_rows 合并资源视图。test_fit_ap_global_serial_unique.py 分别验证 AC 范围资源索引和全局实体索引。重建时核对实际索引定义，避免以裸 serial_number 误合并多 AC 记录。

原始样本沿用 tests/fixtures/h3c/ac 下的文件。real_fit_ap_lldp_neighbor.txt 的 SHA-256 为 F66AE753891E246FEBF4AF08E94AB9A7658C72C746079AD0382A23DDF9C91D5A。real_fit_ap_transceiver_diagnosis.txt 为 36A090066FED61D974256985372E1B33167699C4EF7886D415BCF7DDE070E20A。两个输入由 test_ac_management.py 的 test_fit_ap_optical_parser_handles_real_machine_lldp_and_transceiver 消费。

定向基线运行 test_fit_ap_global_serial_unique.py、test_fit_ap_identity_reconciliation.py、test_fit_ap_optical_partial_success.py、test_rail_ap_design_repository.py，42 项通过。设计快照、实际资源、点位身份和关联历史的真实行数见 DOMAIN_DATA_MODEL.md。完整回放还需逐 AP 对比规范化序列号、MAC、AC、Radio、LLDP、冲突、去重与绑定。工程关联按稳定点位 ID 和实际 AP 身份复核，并覆盖解除、更换、版本同步、Excel 往返与原始输入回放。

## Phase 2 回归记录

改造前定向基线 42 项通过。变更后 API、持久任务、轨交、设计及身份套件 77 项通过，查询、导出、AP、快照及设计套件 108 项通过，元数据及光衰套件 11 项通过，Renderer 定向 35 项通过。各组有重叠。补充的 API、持久任务与现场回传套件 32 项通过。候选保留设备原始库及设计增量。光衰 DTO 分别暴露 ap_observation 和 switch_observation。真实 Electron 中的绑定更换、版本迁移、两侧观测详情仍待逐操作验收。

## 2026-12-08 九局点 staging 复核

候选 Electron 在 1920×1080 和 2560×1440 下均打开实际 AP 完整详情。示例 24.KXL-S-01 显示两个 Radio、LLDP、AP 侧 −13.10 dBm、交换机侧 −12.98 dBm 及数据过期状态。杭州 9 号线与 hzl10 往返切换成功，hzl10 页面显示 948 个 AP、1,896 条 Radio。

候选 Electron 已实际将 28.XSL-S-01 关联到 YAP26-01，应用重启后再次打开仍显示该绑定，解除后历史包含建立和解除两条记录与原因。重启前后为两个不同源码工作树状态。截图 actual-ap-associated-after-restart.png 和 actual-ap-association-history.png 保存在任务证据目录。批量关联、版本迁移预览和版本恢复仍待真实 UI 验收。

## 2026-12-08 最新候选复核

新增 9 个实际 AP 均有 10 个成功采集批次佐证，Radio 与 LLDP 逐实体校验。重启后 FIT-AP 列表共 948 条，13.YSL 精确返回 9 条。截图 hzl10-13-ysl-after-restart.png。
