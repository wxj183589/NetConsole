# DOT-V2-THIRD-ROUND-REPORT

核验日期：2026-12-31（UTC+08:00）

V2 固定源码：9d2b3510358de1e63dd688dca97a763170a42bbb。V1 现场资产只读；本轮仅在 VLAB 执行纯 Parser、SQL 只读对账及生成脱敏材料，不进行 Product 运行或历史迁移。

## 汇总：真实样本→Parser→工程 Expected
| 专项 | 结果 | 边界 |
| --- | --- | --- |
| D08 | 9693/9693质量→时间选择核证；杭10剩余4条DEVICE_TIME；9693报头元数据缺陷 | 纯Parser，不是V2 Product缺陷全链证据 |
| D09 | 杭9 97、杭10 639同MAC/SN/AC改址；6 G1 | 历史复用、换机、租约UNKNOWN |
| D10 | 在线141743 unresolved；离线1166337；四个原文解析164261计数一致 | 不是所有字段或关联都核证 |
| D11 | 14 G0、6 G1、0 G2 | 脱敏样本，生产实际运行待验 |
| D12 | 1 CONFIRMED_DEFECT、3 DATA_GAP、2 SEMANTIC_GAP、3 NOT_VERIFIED | 不擅自修改架构，不新增第二研发任务板 |
WMESH/IFNET/CFGMAN 真实输入 9,693 条：泛化 Parser 可解析 9,693；专用事件 PARSED 9,481、PARTIAL 212，事件类型 9,693/9,693 与 V1 等同；共同存在 peer MAC 9,391/9,391 一致；previous peer 2,842/2,842 一致。所有报头都有显式年份、无显式 UTC offset；通用元数据缺陷是独立的。离线 MESH parser 4 个 SHA 精确命中的真实文件计数通过，完整字段未知。
真实规则：时钟偏移不等于传输延时，业务事件与接收时间不同；变更 IP 不等于新设备；当前身份关系不证明历史时点；空关系不能按名字/IP补全。现场数据不作运行时依赖，不导入旧数据。
## ROG 接力
立即复现并修复 D12-01；以 G0/G1 定向回归。其它数据或语义缺口按 D12 分类。待独立 VLAB Product 运行后完成 Raw/Facts/Current/History、整数身份、统一任务、异常恢复以及冷读，否则不授 G2。原始数据/代码未更改；只读已提取文件及固定源码，不重扫 E:\1。GitHub 只同步脱敏六份报告、样本和 manifest 及独立同步报告；完整证据 JSON 保留本机 VLAB，不提交。
