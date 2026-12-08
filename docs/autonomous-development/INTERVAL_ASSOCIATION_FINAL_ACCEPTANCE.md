# TASK-02 正式区间关联验收

状态为 **PARTIAL**。2026-12-09 已完成九站资源盘点、杭 9 正式方向段补齐和独立预览复查。安装态操作及审计确认历史需要分别核对。

## 来源与实际修复

杭 9 的两台 AP 都保留了实际设备与已发布设计点的稳定关联。发布数据提供两端车站 UID、方向与里程，正式基础数据原先缺少与之对应的方向段，工作台查询因而无法返回正式区间。4,332 台现有 FIT-AP 中仅 2 台存在活动设计关联，其他 4,330 台在资源审计中单列。[九站基线](TASK02_ENGINEERING_BASELINE.md)

原始《杭州地铁9号线二期PIS车地无线系统AP布点方案_v1.0.2(20251107)-190个AP.xlsx》的 SHA-256 为 `b311e55d4b4d02833abd20e72406a3b68bf8f5cfd177c79b58d0d41962ee6b3d`。右线正线段 H45 为 YAP25-02，同一行里程 50,930 米。AP归属区间 A4 和 A5 分别记载康泰路站和星河北路站。组织结构的 927 泉漳站登记了星河北路站别名，926 正式名为康泰路站。“康慈路”的工程命名尚待本项来源核实。

正式根 `D:\NetConsoleData-124` 的杭 9 单库新增 2 个方向段，里程窗 50,115–51,370 米。上下行反向使用相同车站端点，共用物理身份 `interval:cc40445463f11081`。写前 Windows 独占句柄检查通过，SQLite Backup API 备份 67,796,992 字节，SHA-256 为 `9fb89e79d6a518d0e3a53d95cea98baf419a09e686ac074ad3b835b36b3170d9`。备份恢复到内存后与原库逐项比较。写后 SQLite 校验通过，重复预览零新增，设计与关联数据摘要一致。收据位于 Workspace 的 `test-data/NetConsole/_evidence/task02-engineering/quanzhang-section-apply/`。

## 测试与空间

区间恢复、区段生成及设计仓储组合测试 27 项通过。该次运行回收 117 个文件、37,777,776 个分配字节，保留单库回滚备份及收据。测试结果见 `test-data/NetConsole/_evidence/task02-engineering/combined-interval-acceptance/`。
