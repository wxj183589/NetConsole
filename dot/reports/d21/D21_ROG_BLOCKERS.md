# D21｜ROG 实施阻塞与验收顺序

基线 `3ace2693f1a05231feac9c35976a32c3235f1d89`。以下是 Dot 独立审核交接，不是群聊任务派发。P0 指新 FIT-AP/四库身份 **进入正式 Product 前**必须关闭的实际契约或实现缺口；并非把未实现的新设计误报为当前旧版生产故障。所有测试计划 NOT RUN，实际执行由 ROG 授权、使用独立 VLAB；不在正式根下执行破坏行为。

## P0：实施阻塞

| ID | 证据和根因 | 由 ROG 确认/实现 | 验收证据 |
|---|---|---|---|
| D21-P0-01 唯一分配权及类型隔离 | B215 ADR L22–44、B216 L7–26：登记/权威方案 PROPOSED；当前 foundation L1375–1398 单 devices 自增并含 fit_ap；新 resource_identities/fit_ap_devices 不在 src DDL | 唯一 CONTROL 签发、Static resource_identities 单 ledger；devices 与 fit_ap_devices 物理分离，class不可变，登记与子表恰一原子提交；禁止双 registry、分别自增、裸类型猜测 | 新实际 DDL/版本、两者交错编号、并发、事务回滚、class/子表 FK、反向恰一、退役不复用、根与 site 校验、wire 2^53/2^63 边界；H01/I01/I02 |
| D21-P0-02 普通设备签发锚 | ADR L98–104 将稳定锚定义为原 AC Task+kind+ordinal；B216 S0/S1 前提 Raw/receipt 已封存。现有普通设备 CRUD/导入/替换并不总有 AC Task 或 Raw；不能将 AC 观察凭证伪造给普通 DEVICE | 对每类需签发操作定义 durable operation-specific request/ordinal、授权与 immutable input digest（例如普通创建请求、批次导入清单、显式换机），同一 CONTROL RESERVE gate、原决定重试；AP 仍保持原 AC observation anchor | 每种入口失败/响应丢失后重试同 ID；改输入冲突、回滚烧号、无孤儿、普通和 AP 并发无号撞；仅依赖 Raw 的入口适用 Raw-first |
| D21-P0-03 HEAD/anchor/预留和跨根 | B216 L14–67 提案：S1/S2/S3/S4/S5、原生身份/ACL/双锁/epoch 尚未实现；现有 native 小原语不等于反回滚 authority | 冻结记录 schema/字节、签名或授权语义、flush/readback、anchor 原子更新见证、native identity 规则、commit witness digest 的非循环定义（不得把自身包含在被哈希范围）、锁顺序和失败只读；预留后即使回滚永久烧号；同根接管、新根 REBIND/旧根撤销 | H02-H05/H07-H12 全窗口隔离 VLAB Windows 强退、原生 identity、epoch 及唯一 authority/guard，文件和 DB SHA、重复恢复/无二次发号/旧 writer 拒绝；不得以路径/PID/最大 ID/SQLite sequence 替代 |
| D21-P0-04 DATA 局部分歧与执行锚 | B216 HEAD 主要含 Static generation/digest 和 root/file identity；highwater 不覆盖 Task/Session；现有 foundation L1475–1487 Task 自增及 History 架构。风险推演：同文件身份的 Tasks/History/Raw 内容回滚若 Static 保持新值，可能重用 task/session 数值或让 observation anchor 与旧事件撞键；本轮未观察真实故障 | 明确旧 DATA/局部库回滚威胁边界，保护任务/接纳稳定身份、证据链和终态高水位（可用独立受信持久 execution ID 或可信 task 水位/终态见证，不引入 UUID 业务身份）；未核证的 partial restore 拒写，外部授权恢复；确保 Raw 原证据不被静默丢弃 | 原生独立副本仅一库/Raw 旧状态恢复、同名替换/内容回滚/任务重号、重复回放，检测并拒绝/授权恢复，不覆盖原 decision/History、 不误签发新号 |
| D21-P0-05 四库分型与消费者接管 | foundation L297–339,L619–631,L1439–1447；v2_persistent_fit_ap_target.py L12–63 强制 AP address_id/role、AC/AP 同 source/generation，实际 D17 两线 AP 无管理地址/source bindings；ADR L54–77 提案区分两栏来源 | DEVICE_ENDPOINT 与 FIT_AP_OBSERVED_TARGET、SITE_SCOPE 精确 DTO/Repo/Raw/admission/History；AC collector 与 AP subject、原归属 revision、execution_source/gen 与 observation_source/gen 分别核证，类型不可从 op 或裸号猜。AP 直接连接仅基于 AC 核证的 captured_ip，不设 AP address_id/role；无有效观察时拒绝直连；site SYSLOG 五 NULL 合法 | 普通 API CRUD/批退/终端/普通采集拒 AP；AC盘点一任务多观察（不伪建任务）；普通 PRIMARY/BACKUP语义保持；跨site/AC/源、错误角色、过期观察、旧归属/退役和高整数 wire；冷读原归属 |
| D21-P0-06 证据发布与 Current/recovery | B215 L79–127、B216 L37–67 指定意图/稳定键/发布链，当前新契约未落地；现有 Raw 与 Static/三库不能视为单事务；现有 AC batch 已返回但未封存命令可能在硬退出丢失（v2_persistent_fit_ap_resources.py:328–416） | 实现完整原 receipt、每条观察锚与已发布 identity/owner/intent→ID，明确预封存崩溃窗口与必要命令级耐久边界；未封存不得冒充成功；旧 Raw-only 保留诊断，明确可核证重放、不二次 SSH、幂等事实；Static改派/退役与 Current发布共用 gate/CAS、同源比较/跨源不可比较不覆盖 | X01/X02/C01–C03、H05/H06/H11，Raw字节、receipt及四库计数/终态、旧/冲突 facts 只进历史、值/来源/版本一致；重启后新进程读回、停止排空、资源释放。命令尚未封存场景单独记录真实能力与限制 |
| D21-P0-07 Product 证据门槛 | 当前 B215/B216 均 PROPOSED；G2=0；现有5G0/2G1测试不证明新四库；D17/18历史证据与旧 fixture 不等于正式链路 | 正式 Windows Product owner/scheduler + 四库新 schema + 真实 AC 必需回执/Raw/Facts/History、正确观察与未决；必要现场/原生数据合法授权；再交 Dot 审核 | exact 源码 SHA、入口/任务/Session、Raw hash/locator/表示层、Current与History、正常停止/强退/新 PID 冷读与资源释放，G2单项授权；D21 Product 尚未验收 |

### 明确整体 CONTROL 回滚威胁边界

B216 L7–12 与 H13（L84）明确：若 CONTROL 及其独立 anchor 在原位一起变成自洽旧状态且无外部触发，本地文件无法区分合法旧时刻。这不是已观察到的攻击，也不是已实现方案的漏洞实测。必须由 ROG 明确接受该边界，保留外部操作者报告/可信证据/撤销授权后拒写与显式恢复流程。如果需求是**无外部触发也必须检测整个权威回滚**，需要独立于回滚域、可信单调见证（不能由本地旧数据自证），在实现及验收前不得宣称绝对反回滚。与 P0-04 部分 DATA 回滚不是同一种边界。

## P1 和可保持 UNKNOWN（不作为第一轮架构实施阻塞）

- D18：历史 Radio/BSSID/peer/拓扑位置/车辆关系不足，保留原状态及原因，不为了匹配率自动改现有身份。未确认 AC 归属或缺少 profile 的 9001 不进入活动实体，不删历史。
- AC 原始认证命令/真实 RFC5424、Radio/WLAN 独立实测样本不足。它们是相应 Product/G2 的证据缺口，不阻止设计、基础 DDL 和隔离合成负例先进行。
- raw representation 明确：SSH 库已解码命令文本不是网络传输原字节。必须按实际可取得表示层保存 raw envelope 和 SHA，禁止把未采集报文伪造为 Golden。
- 统一采集生命周期的 Ground/Catalog 收敛另由 ROG 管理，不由 Dot 调度；本轮 AC stop 单修复已有 CODE/TEST_ASSET，不意味着所有 Owner 已通过真实生命周期。
- 不再开展 AP DHCP 历史地址周期研究。每次 dis wlan ap all 得到的最新 IP 是观测，不能充当全局身份；缺乏观察时拒绝需要直连的操作，而不阻止普通 Static 身份确认。

## 建议 ROG 实施顺序

先冻结 D21-P0-01 至 05 公共契约与威胁模型，明确普通与 AP 签发所有入口；独立实现 SQLite DDL 和 CONTROL/anchor/单 authority，验证 H01–H13；随后 typed target/Repo/GUI/Owner 接线和 Raw/History/Current 原子边界，先运行纯合成负例与 D19 真实脱敏 G0/G1；真实 Product 只在隔离 VLAB，后做 Windows 原生强退和冷读、正式实际 AC/Radio/WLAN 采集、逐项 G2 授权。可并行准备现有测试资产，但不得把 G2 或正式根切换提前。

依据：固定 B215 ADR、B216 contract、源码路径和 SHA 索引详见 [EXECUTIVE SUMMARY](D21_EXECUTIVE_SUMMARY.md)；专项矩阵提供具体验收断言。Dot 只读审核，生产与正式数据不修改。本清单未运行任何真实故障注入。

## 最新远端设计收敛后的实施口径（覆盖上表旧 B216 范围）

实际收口 nc-v2 `4bde678191d2451ed9ec055d6448d7e710719b84` 仅更新 B216 设计文档（提交 `0522779941a99032ec3f4b8218125269c7de8ed4`、`4bde678191d2451ed9ec055d6448d7e710719b84`，最新 blob SHA-256 `5c4e823c2e010f01e808decee75da6c238b910234f874a6ff3324e150e969b5f`）。第7节优先：
- P0-03 首期不实施 REBIND；跨根/复制/同路径替换在任何写入前拒绝（H09/H10/F05），同根 epoch 原生 fencing 仍必须验。
- S1 完整 U 持久核证即不可撤回，HEAD→anchor，S2 才放行使用。首期恢复在无 Static 提交且精确前态时只 ABORTED_BURNED，不自动重做 S3；同观察锚中止后不能换摘要重新发号。存在不明状态拒写。
- RESERVE-U、RESULT-U、EPOCH-U 在头推进后分别业务核证，保持结果互斥；F01–F05 作为首期验收，仍 NOT RUN。
- P0-02 普通签发锚、P0-04 局部 DATA 回滚及执行锚、Static witness 非循环摘要、实际新 schema 与四库/原生恢复落地等原阻塞项仍成立。不要把首期无需支持的转根写入当作强制实现前置条件。

详细对照见 [总裁决最新增量](D21_EXECUTIVE_SUMMARY.md#收口时远端增量复核b217b218优先于正文此前宽范围候选)。本增量只核证 Git blob diff，无生产修改或故障注入。
