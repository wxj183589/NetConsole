# C07 · 车载 MR 切换历史接入 Raw 回执（隔离）

实际调用链：`OnlineMrCollectionService.run` → `OnlineMrCollector` → 默认实时调度的 `TASK_SWITCH_HISTORY` → Netmiko 成功连接上的 `display clock`、`display wlan mesh-link switch-history`。提供可信本地控制器的 `v2_switch_history=MrSwitchHistoryCapture(...)` 时启用；不接受产品请求体中的存储路径或身份代填。默认业务、老格式、配置采集以及 MESH/Channelbusy 流程保持原样。

- 限于 POSIX TEST 的隔离数据根，显式禁止正式写。控制器传入已采纳的 Site/Device 与实际产品站点/整数设备号，及两个同站、同 session/generation 下各自独立的 PRIMARY / BACKUP Source UUID；不由 IP、设备名或内容生成。流代次使用磁盘独占声明，不能重用已打开的代次。连接角色取成功的候选目标，不取配置默认地址或第一尝试，回退连接不会混入主地址流。
- 在旧版文本清理和 latest 样本覆写之前，逐条保存 Netmiko 已解码响应（UTF-8 原样保存，保留 CRLF；**不是** SSH/Telnet 传输字节）。保留命令身份、观测顺序、主机接收时刻和地址角色。保存按回执完成判定，缺少响应不伪造空观测；单条接收后验证上限 1 MiB，Netmiko 内部尚未提供读取阶段同样的硬上限。
- 下一条命令失败或中途取消不清除先前回执。采集继续使用旧轮询/重连策略，不做同一响应的自动重试；下一轮分配新序号。原流中失败的计划命令留下序号缺口，未建立持久失败原因/GAP 投影。存储、身份或超限错误终止该范围，不用重连掩盖；旧投影失败不撤销 Raw，不触发设备重连。
- 验证：模拟 Netmiko 登录与通道，没有外部连接；执行实际产品定时调度、主备回退、原文字节比对、首条成功/第二条失败、后续原角色重试、停止、业务层异常和写盘失败。不表示完整 C07、MESH repeat-stream、实时前端、Windows、近现场或生产通过。
