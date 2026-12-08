# 无线管理、设计版本和 HCL 定向验收

2026-12-08，源码 Electron 与项目隔离数据。整体状态 **PARTIAL**。

| 场景 | 结果 | 本轮证据 |
| --- | --- | --- |
| 杭州 9 号线双尺寸 | PASS | 原生窗口 1920×1080、2560×1440。设备筛选、AC 切换和详情、组织树搜索、站点选择、设计导航各保留截图，共 14 张。 |
| 杭州 10 号线重启 | PASS | 内网身份回放库设备筛选、AC 详情显示 939 个 AP；重启后再次打开并核对相同结果。源库无设计项目，页面显示“当前局点暂无设计项目”。 |
| 重建库 AC 摘要 | PASS | 修复 fc095a34 后，hzl10 为 1 个 AC、939 个 AP、1896 条 Radio；hzdt-09 为 2 个 AC、189 个 AP、378 条 Radio。Python 查询及 API 契约 43 项通过。 |
| 合成局点设计草稿 | PASS | UI 编辑并保存设计说明，SQLite revision 更新，应用重启后读到相同说明，再从 UI 恢复原值。UI 新建 V3 草稿。通过仓储准备历史版本后，在 UI 将归档的 V3 恢复为 V5 草稿，V4 保持已发布。 |
| 实际 AP 设计关联 | PARTIAL | 合成局点缺少正式车站和 LLDP 确认。Electron 调用正式关联接口返回 422；有效关联、解除与历史由定向仓储测试覆盖，正向桌面操作仍待验收。 |
| HCL AC 实采 | PASS | WX5540H-HCL 资源采集执行 11 条命令，返回 SUCCESS_WITH_ROWS，解析 2 台 WA6320-HCL。采集写入隔离数据库。 |
| HCL 交换机 | PASS | S6850 的只读 SSH 命令和产品解析器取得 55 条有效接口 RX、2 条 LLDP 邻居。 |
| HCL AP 侧收光 | BLOCKED | 既有 Telnet 端点的直连采集失败。其中 .4 返回 auth_failed，.101 的独立 TCP 23 检查超时。两端均保留失败状态，本轮未取得有效 AP RX。 |
| 无人值守 Fast Ping | PASS | FleetPingSupervisor 启动真实 fping worker 轮询两个 HCL 目标，10 次响应、0 次丢包、0 条 worker 警告。正常停止后进程数为 0，再等一个采样周期计数保持不变。 |

本机证据以 Workspace 为根。双尺寸结果见 `test-data/NetConsole/domain-evidence-01a2524b/native-{1920,2560}.json`。重启、设计版本和 HCL 证据见 `test-data/NetConsole/v124-synthetic-design/` 下的 `hzl10-{before,after}.json`、`native-design-edit.json`、`native-clone.json`、`native-restore-version.json`、`live-hcl*.json`。

PRODUCTION_DATA_MODIFIED=0  
DATABASES_REMOVED=0
