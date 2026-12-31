# DOT-D13-H3C-PARSER-RETEST-PENDING

核验日期：2026-12-31（UTC+08:00）。只读取既有 VLAB 中 SHA 核证的隔离资产；不扫描 E:\1，不修改原始数据、V2 代码，不进行迁移。

状态：WAIT_ROG_EXACT_FIX_SHA。尚未收到 ROG 明确修复提交/运行请求，故没有执行修复验收，不能标 PASS。
- 原始基线：9d2b3510358de1e63dd688dca97a763170a42bbb；第三阶段 9,693 条真实报文，通用头部字段失败 9,693/9,693；专用事件类型 9,693/9,693 与 V1 一致。
- D16 独立脱敏基线检查：14/14 专用字段一致，14/14 头部 hostname/年份复现旧缺陷；不是修复复测。
- 待 ROG 提供：完整修复 SHA，明确待验范围；若需 Product 四库和 G2，请提供独立 VLAB 输出。
## 精确复测契约
固定修复 SHA，只在隔离目录提取必要 Parser 源码。逐条核对原 NDJSON SHA、原始行、payload 与源数据库引用；9,693 个原始输入不得新增/删减，Raw 字节保持原样。检查 H3C 年后主机 token、reported_time_text 中年份和本地时钟文本、无显式 UTC offset 不构造 aware instant；专用事件类型/状态/已存在的指标/peer 与 previous peer 保持一致；分别报告解析异常、PARTIAL、未知时间。14 条 G0 使用 D16 补充 manifest 的结构化断言和实际 SHA。维持 G0/G1，不把 pure parser 通过当 Product 或 G2。未经明确修复 SHA 不检出 C/D 其它分支或自行改代码。
