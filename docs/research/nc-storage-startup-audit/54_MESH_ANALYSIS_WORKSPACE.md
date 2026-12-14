# D1.2 MESH 分析工作区

## 保留的专业能力

MESH 继续使用独立 `/rail-transit/mesh-analysis` 页面，保留原始日志导入/扫描、ACTIVE/备用链路、RSSI、CPU、Memory、TxBusy、RxBusy、Rate、Noise、TxDesFreeCnt、Counter、原始来源、详情、图表和导出能力。

本轮不把 MESH 页面嵌入 History。新增 `V2StatusStrip` 显示来源数、当前 MR、链路记录和解析状态；链路明细增加表格/虚拟列表切换，复用 Syslog 的 `V2VirtualDataList`，但查询、缓存、图表和原始日志生命周期仍由 MESH 自己管理。

## Electron 结果

`07-mesh-1600x900-after.png` 来自真实 Electron。隔离运行时显示 0 个持久化来源，页面仍能加载、显示状态、筛选栏和空数据边界。由于没有链路行，虚拟列表的实际大数据滚动只通过组件测试验证，真实长链路滚动为 NOT VERIFIED。

## 数据安全

没有扫描 HZL10 备份，也没有导入、迁移、修改 MESH Raw 或数据库。
