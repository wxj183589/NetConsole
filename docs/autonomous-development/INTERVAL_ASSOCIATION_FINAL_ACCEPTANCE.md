# TASK-02 正式区间关联验收

状态为 **PARTIAL**。2026-12-09 已完成九站盘点、杭 9 正式数据修复和候选源码 Electron 双分辨率验收。安装版读回另行记录。

## 来源与实际修复

杭 9 的两台 AP 都保留了实际设备与已发布设计点的稳定关联。发布数据提供两端车站 UID、方向与里程，正式基础数据原先缺少与之对应的方向段，工作台查询因而无法返回正式区间。4,332 台现有 FIT-AP 中仅 2 台存在活动设计关联，其他 4,330 台在资源审计中单列。[九站基线](TASK02_ENGINEERING_BASELINE.md)

原始《杭州地铁9号线二期PIS车地无线系统AP布点方案_v1.0.2(20251107)-190个AP.xlsx》的 SHA-256 为 `b311e55d4b4d02833abd20e72406a3b68bf8f5cfd177c79b58d0d41962ee6b3d`。右线正线段 H45 为 YAP25-02，同一行里程 50,930 米。AP归属区间 A4 和 A5 分别记载康泰路站和星河北路站。组织结构的 927 泉漳站登记了星河北路站别名，926 正式名为康泰路站。“康慈路”的工程命名尚待本项来源核实。

正式根 `D:\NetConsoleData-124` 的杭 9 单库新增 2 个方向段，里程窗 50,115–51,370 米。上下行反向使用相同车站端点，共用物理身份 `interval:cc40445463f11081`。写前 Windows 独占句柄检查通过，SQLite Backup API 备份 67,796,992 字节，SHA-256 为 `9fb89e79d6a518d0e3a53d95cea98baf419a09e686ac074ad3b835b36b3170d9`。备份恢复到内存后与原库逐项比较。写后 SQLite 校验通过，重复预览零新增，设计与关联数据摘要一致。收据位于 Workspace 的 `test-data/NetConsole/_evidence/task02-engineering/quanzhang-section-apply/`。

## 测试与空间

正式方向段写入后，身份索引仍指向旧来源 revision。轨旁查询已按精确 LLDP 命中 30 台泉漳 AP，站点工作台却因缺少有效身份索引键而跳过它们。使用既有单库 `current` 身份索引重建入口后，派生状态从 stale 变为 ready，189 条当前资源的 UUID、MAC 和序列号逐行一致。工作台重新读到站点后，通过原有批量关联服务确认两台 AP，关联变更历史保存了物理 UID。二次事务备份 67,817,472 字节，SHA-256 为 `5107d38f69ef348b5a3cd20a016faec034e9b92bf28eb0895fc4ae0489f4fe87`。独立进程复查待确认数从 2 降至 0。两条活动关联仍指向同一发布版本，设计版本记录逐行一致。回滚收据位于 `test-data/NetConsole/_evidence/task02-engineering/quanzhang-confirm-formal/`。

候选源码 Electron 在 1920×1080 和 2560×1440 窗口核验了泉漳 AP 的端口、正式区间、YAP25-02、上行、YDK50+930，并通过区间筛选。另在 926 站检查组织树与区间视图。截图、脚本和摘要位于 `test-data/NetConsole/_evidence/task02-engineering/source-electron/`。该隔离切片只包含一个已关联 AP，筛选结果数量按切片解释。

区间恢复、区段生成及设计仓储组合测试 27 项通过。该次运行回收 117 个文件、37,777,776 个分配字节，保留单库回滚备份及收据。测试结果见 `test-data/NetConsole/_evidence/task02-engineering/combined-interval-acceptance/`。
