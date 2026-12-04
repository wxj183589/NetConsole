# 组织结构测试报告

日期：2026-12-04

## 定向结果

| 检查 | 结果 |
| --- | --- |
| Python 组织结构与关系定向回归 | PASS，27 项 |
| Renderer 最终组织工作台定向回归 | PASS，4 个文件、15 项 |
| 真实 Electron 1920×1080 / 2560×1440 | PASS，三栏工作台、工程属性和 922 删除预检 |
| 隔离 candidate 删除链 | PASS，调整归属 → `CAN_DELETE` → 删除 → 完整性 `ok` |

新增覆盖：节点属性独立语义、车辆段/停车场删除预检、`device_station_field` 设备名称与档案、单设备归属调整、并发 revision 阻止、事务合并、当前行物理删除、历史墓碑、右键菜单契约、AP 虚拟资源入口及过滤器。

真实开发库只读预检：`922-车辆段` 正确返回 `REQUIRES_MERGE`，引用设备名称为 `922-车辆段`。单库 candidate 完成“调整归属 → `CAN_DELETE` → 物理删除”，完整性检查为 `ok`，原开发库 SHA-256 未变化。

## 完整门禁

统一入口：`python -m scripts.quality.local_gate --mode full`

| 套件 | 结果 |
| --- | --- |
| Root layout | PASS |
| Workspace layout | PASS；首轮发现的截图目录位置已修正为 `reports/tests/organization-workbench-20261204` |
| Renderer 全量 | PASS，243 个文件、1767 项；TypeScript 和 production build PASS |
| Python 全量 | PARTIAL，6153 passed、3 skipped、1 failed |
| Electron | PASS，43 个文件、345 项；typecheck、Main/Preload build PASS |
| Architecture guards | PASS，12/12 |
| Main contract smoke | PASS，12 项 |
| Ruff 全量 | PASS |
| Docs/path guards | PASS，22 项 |
| Git diff check | PASS |

唯一失败为 `tests/test_h3c_adapter.py::test_ac_persist_auto_ap_commands_include_save_force_only_in_action_profile`：测试期望 FIT-AP 详情命令包含 `display wlan ap-group`，当前生产命令配置没有该项。本任务没有修改 H3C 命令配置，未为组织结构交付擅自改变设备采集行为，因此 Full Gate 状态为 `PARTIAL`。

最终 Python 运行的退出清理阶段出现 Ground 后台测试线程与临时目录清理竞争警告，但没有形成第二个测试失败；Local Gate 返回后对应精确运行目录已由测试框架清理，不存在残留测试数据。

## 未执行边界

- 安装版与便携版 package smoke：NOT RUN，本任务不修改打包链和安装制品；
- 真实设备配置写入：NOT RUN，任务明确禁止；
- 真实开发库删除/归属迁移：NOT RUN，只读展示与依赖预检；
- 生产数据验证：NOT RUN，任务明确禁止修改生产数据。

`PRODUCTION_DATA_MODIFIED=0`
`DATABASES_REMOVED=0`
