# DOT-D16-GOLDEN-EXPECTED-REFINEMENT

核验日期：2026-12-31（UTC+08:00）。只读取既有 VLAB 中 SHA 核证的隔离资产；不扫描 E:\1，不修改原始数据、V2 代码，不进行迁移。

## 结构化补充与核证
- 原 20 个样本所有字节未改；VLAB 副本、独立工作区样本及既有 manifest SHA 20/20 一致。
- 14/14 G0：固定第三阶段 Parser 的专用规范化字段逐项重跑一致；14/14 复现通用报头 hostname 错位、年份丢失，offset 无法判定时不产生 aware instant。
- 6/6 G1：重新定位原 DB 状态记录、原状态 SHA 和记录时间，精确对账同 MAC、SN、AC 及地址变化；未来 V2 integer ID 保留等仅为待 Product 验收的断言。
- G0=14、G1=6、G2=0。D14 地址复用和 D15 未决关联举证为 ungraded，不伪造 Expected；原 Golden 不升级。
结构化补充 D16-GOLDEN-EXPECTED-SUPPLEMENT.json 按每个样本给出具体核证字段、原始 DB/记录 SHA、输入文件 SHA、期望、基线实际结果、UNKNOWN 及不应断言的字段。该文件引用原样本，不复制或重写；D13 仅在 ROG 给出准确 fix SHA 后执行。
原 manifest SHA-256：0e0f03eb8fc09631ef592e8e585dbdc79210234d64990c9e2cbf642125b45cfc
