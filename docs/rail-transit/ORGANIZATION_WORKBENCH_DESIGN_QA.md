# 组织结构工作台设计验收

## 范围

- 正线车站工程区域动态显示；
- COCC、BOCC 专属工作台；
- AC 物理归属与服务车站关系分离；
- 车站交换机、物理端口和 FIT-AP 导航；
- 统一双线逻辑地图；
- 移除组织结构全局 AP 资源视图。

## 自动化结果

- 组织结构、AP 归属、旧 schema 兼容和关系应用定向 Python 测试通过；
- 组织结构 Renderer 组件定向测试通过；
- Renderer 类型检查和生产构建通过；
- 修改范围 Ruff 通过；
- L4 完整门禁中 Renderer 全量 `1773` 项、Electron `345` 项、架构守卫
  `12/12`、主契约 `12` 项、文档路径 `22` 项及 Ruff 全量均通过；
- Python 全量为 `6160 passed, 3 skipped, 1 failed`。唯一失败是本任务未修改的
  `tests/test_h3c_adapter.py::test_ac_persist_auto_ap_commands_include_save_force_only_in_action_profile`，
  当前命令画像与既有测试对 `display wlan ap-group` 的预期不一致；
- Workspace 布局检查被本任务开始前已存在的
  `temp/station-ap-candidate-runtime-20261205` 和
  `temp/station-ap-runtime-20261204` 阻断。本任务没有删除、移动或改写这些未知归属目录。

## Electron 结果

使用真实开发数据库经 SQLite Backup API 生成的单库隔离 candidate，在
1920 x 1080 和 2560 x 1440 下完成以下检查：

- 港北路站正式 `track_facilities` 为空时只显示上行、下行区域；
- COCC 真实统计为 5 台设备，其中 3 台 AC、2 台交换机；
- BOCC 真实统计为 2 台设备，其中 1 台 AC、1 台交换机；
- AP 详情和控制中心设备详情可以打开；
- 组织结构不存在全局 AP 资源视图入口；
- 页面没有视口级横向溢出。

截图与机器可读结果位于 Workspace 的
`reports/tests/station-ap-workbench-20261204/`，不提交运行证据到产品仓库。

## 未满足的真实数据前置条件

- 真实开发数据没有配置任何车站 `track_facilities`，因此不能提供真实存车线或出入线车站截图；
- 真实开发数据的车站 `center_mileage_m` 均为空，因此双线地图按契约显示“待配置”，不能提供三个连续里程车站截图；
- 真实开发数据没有 AC 服务车站关系，因此不能验证多站服务展示。

这些缺口不能通过 AP 名称、站点编号或 Mock 数据推断补齐。

final result: blocked
