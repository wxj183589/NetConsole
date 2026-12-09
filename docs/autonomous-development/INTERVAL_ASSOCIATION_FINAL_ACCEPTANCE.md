# TASK-02 正式区间关联验收

状态为 **PARTIAL**。2026-12-09 已完成九站盘点、杭 9 正式数据修复，以及候选源码和正式安装版的定向 Electron 验收。实际操作覆盖泉漳站的两条已确认关联。

## 来源与实际修复

杭 9 的两台 AP 都保留了实际设备与已发布设计点的稳定关联。发布数据提供两端车站 UID、方向与里程，正式基础数据原先缺少与之对应的方向段，工作台查询因而无法返回正式区间。4,332 台现有 FIT-AP 中仅 2 台存在活动设计关联，其他 4,330 台在资源审计中单列。[九站基线](TASK02_ENGINEERING_BASELINE.md)

原始《杭州地铁9号线二期PIS车地无线系统AP布点方案_v1.0.2(20251107)-190个AP.xlsx》的 SHA-256 为 `b311e55d4b4d02833abd20e72406a3b68bf8f5cfd177c79b58d0d41962ee6b3d`。右线正线段 H45 为 YAP25-02，同一行里程 50,930 米。AP归属区间 A4 和 A5 分别记载康泰路站和星河北路站。组织结构的 927 泉漳站登记了星河北路站别名，926 正式名为康泰路站。“康慈路”的工程命名尚待本项来源核实。

正式根 `D:\NetConsoleData-124` 的杭 9 单库新增 2 个方向段，里程窗 50,115–51,370 米。上下行反向使用相同车站端点，共用物理身份 `interval:cc40445463f11081`。写前 Windows 独占句柄检查通过，SQLite Backup API 备份 67,796,992 字节，SHA-256 为 `9fb89e79d6a518d0e3a53d95cea98baf419a09e686ac074ad3b835b36b3170d9`。备份恢复到内存后与原库逐项比较。写后 SQLite 校验通过，重复预览零新增，设计与关联数据摘要一致。收据位于 Workspace 的 `test-data/NetConsole/_evidence/task02-engineering/quanzhang-section-apply/`。

## 测试与空间

正式方向段写入后，身份索引仍指向旧来源 revision。轨旁查询已按精确 LLDP 命中 30 台泉漳 AP，站点工作台却因缺少有效身份索引键而跳过它们。使用既有单库 `current` 身份索引重建入口后，派生状态从 stale 变为 ready，189 条当前资源的 UUID、MAC 和序列号逐行一致。工作台重新读到站点后，通过原有批量关联服务确认两台 AP，关联变更历史保存了物理 UID。二次事务备份 67,817,472 字节，SHA-256 为 `5107d38f69ef348b5a3cd20a016faec034e9b92bf28eb0895fc4ae0489f4fe87`。独立进程复查待确认数从 2 降至 0。两条活动关联仍指向同一发布版本，设计版本记录逐行一致。回滚收据位于 `test-data/NetConsole/_evidence/task02-engineering/quanzhang-confirm-formal/`。

候选源码 Electron 在 1920×1080 和 2560×1440 窗口核验了泉漳 AP 的端口、正式区间、YAP25-02、上行、YDK50+930，并通过区间筛选。另在 926 站检查组织树与区间视图。截图、脚本和摘要位于 `test-data/NetConsole/_evidence/task02-engineering/source-electron/`。该隔离切片只包含一个已关联 AP，筛选结果数量按切片解释。

区间恢复、区段生成及设计仓储组合测试 27 项通过。该次运行回收 117 个文件、37,777,776 个分配字节，保留单库回滚备份及收据。测试结果见 `test-data/NetConsole/_evidence/task02-engineering/combined-interval-acceptance/`。

## 正式安装版

1.5.24.0 使用正式根 `D:\NetConsoleData-124`，Backend、Renderer 与托盘均读回活动局点 `hzdt-09`。组织结构选择 927 泉漳站后，在设备表和 AP 详情的工程归属面板查询两台 AP。两台显示已关联，正式方向段均为「康泰路站–泉漳站–上行」。

| 实际 AP | 物理接口 | 设计点位 | 公里标 |
| --- | --- | --- | --- |
| 27.QZ-S-02 | GE2/0/3 | YAP25-02 | YDK50+930 |
| 27.QZ-S-01 | GE2/0/1 | YAP25-01 | YDK50+810 |

重启前后均以 Electron 实际内容区 1920×1080 和 2560×1440 重复查询，外框实测为 2560×1552。重启前的结构化读回保存在 Workspace 的 `reports/maintenance/task02-installed-check.json`。重启后证据为四张 PNG 和安装版重启日志，PNG 像素与 SHA-256 复核索引为 `reports/maintenance/task02-installed-restart-screenshot-index.json`。候选源码的共享区间筛选和交互更新见上节。正式名称采用 926 康泰路站、927 泉漳站。设计资料的星河北路站对应 927 的工程别名，康慈路异文未取得同一节点证据。

本次应用正常退出。日志记录 Backend PID 54120 以状态码 0 退出，应用于 2026-12-08T21:27:52.680Z 完成关闭。退出后系统未发现安装目录所属进程。启动与重启日志均确认现场采集停用，活动局点保持杭州 9。

## 源码 Electron 工程归属写入与重启

在 Workspace 的验收副本中，使用泉漳站 GE2/0/1、GE2/0/3 两条最小设备事实，通过精确 LLDP 识别两台 AP。源码 Electron 使用带来源摘要的 `copy_validation` 局点及副本写入开关。两台 AP 在设备视图内批量选择区间、上行和「康泰路站-泉漳站-上行」。预览分别列出两台 AP，确认后界面提示保存成功。退出源码 Electron 后重新启动，工作台再次显示两条相同的正式区间归属。该切片覆盖工程区域写入，发布设计关联由正式安装版验收覆盖。证据位于 Workspace 的 `test-data/NetConsole/_evidence/task02-engineering/source-electron/restart-results.json`。

四张源码 Electron 步骤截图已复核并保留，文件名、大小和 SHA-256 如下：

| 步骤 | 文件 | 字节 | SHA-256 |
| --- | --- | ---: | --- |
| 编辑 | restart-01-edit.png | 145,132 | BAE15782FE05C0C09BC153C7B6462617D9BA9D1BB4EDF15922B418EC486A1FBE |
| 预览 | restart-02-preview.png | 154,964 | 54866B9B996ED0417026BDADADBD9A0136A9CB815180951DD1D754D465A9F510 |
| 保存 | restart-03-saved.png | 123,939 | 0A6A80EEA4B0669ACE66DFE7E4356407B9450EB341ED2CF5DBEE085782D9B7D4 |
| 重启读回 | restart-04-persisted.png | 120,233 | E2C540FFEBF6B6D7B36AAC1FE5415C2B7064A273BD88F788F073A79961E4065D |

双分辨率源码 Electron 编辑闭环仍为 **NOT RUN**。本轮使用单一 1920×1080 实际窗口和两台 AP 最小 fixture，因此本项不能替代双分辨率证据。报告整体维持 **PARTIAL**，康慈路工程命名仍待原始来源证明。

## 康慈路名称来源复核

2026-12-09 复核正式数据中的站名身份后，926 正式站名为“康泰路站”，927 正式站名为“泉漳站”；“星河北路站”是927登记的工程显示名，历史设计点 YAP25-01、YAP25-02 的区间标签也使用“星河北路站”。现有正式名称映射没有“康慈路”记录，不能据字形或相似度将其登记为康泰路的别名。康慈路保持为用户提供、来源待核实的工程名称。已从本机原始工作簿独立复验文件摘要。右线正线段 A38/B38、A45/H45、A49/B49 分别定位康泰路站里程、YAP25-02 里程及星河北路站里程。全工作簿未发现“康慈路”。该异文仍待权威资料核实，正式区间沿用组织节点支持的名称。

## 2026-12-09 源码 Electron 2560×1440 保存与重启复测

复用 `test-data/NetConsole/_runs/task02-engineering/source-restart` 的泉漳站两台 AP 隔离切片。实际内容区实测 2560×1440。相同区间提交预览返回 HTTP 200 及零变更。随后批量解除隔离样本的工程归属并保存，再通过产品界面把两台 AP 恢复为「康泰路站-泉漳站-上行」。应用进程由 PID 50768 重启为 46996，两台 AP 在设备视图均读回恢复后的区间。历史 1920×1080 和本次 2560×1440 均有同一切片的工程归属写入及重启证据。正式库和设计关联未作写入。

本次四张截图位于 Workspace `test-data/NetConsole/_evidence/task02-engineering/source-electron/`。关键词为 `restart-wide-01-edit.png` 至 `restart-wide-04-persisted.png`。保存和重启图的 SHA-256 分别为 `0a5377f14f47153db631bb8deB967dc7aa06cd6713b76ed84031b9af62fc07dd` 和 `3e525beafacb4631b8177b5a8397d0866235d3fa9fb5ab7a31c21993b4e8e33c`。

区间标签、区段修复预览、AP 设计仓储定向回归合计 14 项通过。隔离切片未载入发布设计关联，双分辨率同一运行中列表、浮动详情、组织结构及设计页面一致性仍待验收。TASK-02 保持 PARTIAL。
