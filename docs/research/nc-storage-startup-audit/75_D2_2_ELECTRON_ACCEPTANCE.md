# D2.2｜Electron 三分辨率与多局点验收

状态：`NOT VERIFIED`

## 已完成的非 GUI 证据

- AC Archive API/Adapter 代码和 History V2 定向测试通过。
- Renderer `vue-tsc --noEmit` 通过。
- hzdt-09、宁波12号线、hzl10 真实 immutable Reader 读取和缓存隔离通过。
- 站点和来源身份进入 Reader/cache key；同名设备/Link ID 不跨站复用。

## 未执行项目

| 项目 | 1920x1080 | 2560x1440 | 3840x2160 |
| --- | --- | --- | --- |
| 首屏加载 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Link 分页 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 大列表滚动 FPS | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 图表更新耗时 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Renderer/Backend RSS | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Site 切换与取消 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |

## 原因

项目默认真实 Electron Authority 是 `D:\NetConsoleData-dev`。本轮不能未经授权把 D2.2 新数据根注册为默认 Authority，也不能让 Electron 启动时创建/迁移/回填真实数据库。因此没有用模拟数据或自动化测试冒充真实 GUI 验收。

## 后续验收门槛

在明确的只读/隔离 Authority 下，固定三局点和三分辨率，记录 backend ready、renderer mounted、interactive、首屏、查询 P50/P95、滚动 FPS、图表更新、取消响应、RSS、站点切换和数据源切换；同时记录启动前后数据根文件清单及 WAL/SHM 状态。

