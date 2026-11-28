# Phase 5.2 配置版本

设备档案可比较最近两个运行版本或勾选任意两条记录。版本信息 JSON 包含文件字节和规范化 SHA-256。任务中心透传历史配置制品的 SHA-256 给 Electron 保存校验。

只读盘点 HZL9、HZL10 两个隔离副本未发现配置快照。实验 AC 留存两条运行、两条保存和两条差异记录，各类型内部摘要相同。原生另存的版本 JSON 和差异 JSON 比较两条真实运行快照，差异 TXT 为 0 字节。真实变更样本为 NOT AVAILABLE。未为制造差异写设备。

Oxidized 的版本路径、Nautobot 的任务数据模型、LibreNMS 与 Netdisco 的设备定位、Tabby 和 WinSCP 的终端与文件交互参考沿用固定证据。本轮无新增外部代码或运行时依赖。[固定版本、许可证和源码](OPEN_SOURCE_REFERENCE_MATRIX.md)
