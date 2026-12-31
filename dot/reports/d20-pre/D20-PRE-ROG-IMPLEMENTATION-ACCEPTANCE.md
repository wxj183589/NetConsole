# D20-PRE｜ROG 实施及验收清单（设计预核）

基线 cc3063967381ad9603ef76c0c6391deb5fa0f115；证据分支承接 d86cf8040734bf9f3c228eec638491f8c60eccb3。此为执行方清单，不替代 ROG VLAB、不授权修改正式数据库。所有未来测试均须绑定实际修复 SHA、实际入口、隔离数据根与证据清单。

| 顺序 | 实施与最小验收 | 必须核对证据 | 当前 |
|---|---|---|---|
| 1 | 冻结统一 registry + 物理分表及 typed target 边界；普通设备表不存在 fit_ap；AC subtype 与 ordinary device 同号 | DDL、ID 上下界/wire、复合 FK、注册/子实体原子性与反向 orphan；跨局点同值负例 | 设计推荐；未实施 |
| 2 | 空库一次初始化四库，FK on，schema/version/root/site 一致；断点失败不发布半初始化库、重启不重建 | 正式 CLI/GUI 实际命令、数据库清单、quick/integrity/FK、manifest、异常恢复；仅隔离副本 | NOT VERIFIED |
| 3 | 用已核证的两线脱敏结构对账 ordinary/AP/AC；9001 orphan 隔离 | 杭9 117/683/3（0/189/494），杭10 76/950/3（0/0/950）；AP 无地址/来源/组织区段不伪造；9001无AC不能误入正式活跃数据；同站 SYSLOG 五NULL合法 | 数据证据 PASS，导入 NOT VERIFIED |
| 4 | 统一分配器并发注册、回滚、重复盘点、同名/冲突/无候选 | AC/AP不同正整数，实体/registry一对一；100并发仅作合成压力；重复证据不增ID；AC APID/唯一 MAC+SN 核验、UNKNOWN/AMBIGUOUS保留 | 未执行 |
| 5 | AC wireless 唯一写入口；普通 create/edit/delete/batch 拒绝 AP；跨 AC/站点/retired/假 ID 拒绝 | GUI/IPC/API/Repository + 4库前后计数；普通 AC/设备正常操作；不以 UI 过滤或HTTP码单独判定 | NOT VERIFIED |
| 6 | 真实 Raw → parser → AC collector+AP subject → Task、Facts、Current、History | source/generation/task/session/launch、receipt SHA/原文长度/位置、两者 identity 及归属版本；失败与 stale generation 不覆盖 Current；unknown保留 | NOT VERIFIED |
| 7 | Radio/WLAN、位置、历史关系及 MR/WMESH peer/local | 父链 exact、历史时点独立证据、跨域/同号拒绝；D18正反例、D19 G0/G1；未核证车辆、Radio、站点、拓扑不补造 | NOT VERIFIED |
| 8 | AP软退役、AC有活动AP时阻止退役、改派保留历史、显式替换换新ID、缺失不自动退役 | 原 owner/current/History/Raw 对账，退役后冷读、回放仍可取、任务拒绝启动；不级联删历史 | NOT VERIFIED |
| 9 | 任务异常/排空/失败/恢复、Raw 冷读，重放幂等 | 新旧进程 PID、任务终态与 drain、Raw 原字节 SHA-256、Facts/History、无双发布、句柄/连接/线程释放 | 等 ROG D20 |
| 10 | 逐样本 G2 授权 | Golden manifest/sample hash、真实 Product SHA、正式入口、Tasks/Raw/Facts/History、Current、停止、新进程冷读、资源释放、恢复以及失败测试 | G2=0；不能提升 |

### 必做的反证

- 旧假设“同值 AC=1/AP=1 也可从裸 ID 推断”：在新方案中登记器禁止同站重复；API 即使收到错误类型、其他局点同值或伪造父链也必须拒绝，不访问另一实体。
- site-scope SYSLOG 仍需合法空 target；拒绝把 NULL 当普通设备/AP，也拒绝强行补充 ID 以通过检查；采用 NULL-safe 且按业务 scope 的跨库对账。
- 受理成功不等于执行成功。Raw 已写而 parser/History 失败，必须保留原 Raw、失败/RAW_ONLY 状态并保持旧 Current；同一 receipt 重放不能重复身份或历史事实。
- 身份的地点继承、历史 AC/Radio/车辆所属不能由当前名称/IP/唯一候选自动确认；无证据保持 UNKNOWN，并记录原因。

### 测试资产与当前缺口

D19 G0 19、G1 21、G2 0；可用于 parser/脱敏投影/反例断言，不能替代新 schema 中正式调用链。真实 RFC5424、AC 命令输入、历史 Radio/站点关联、9001实际用途/所有 Raw 冷读、正式 Windows 生命周期，均未核证。没有为凑覆盖而创建虚构 Golden，也没有重跑 D13。本轮原始数据未读取、未修改、未迁移；不存在现场访问授权。

### 工作界限

先由 ROG 明确公共契约，再用独立 VLAB 验收；正式 V2 数据根不能因本报告被重建、清空或覆盖。正式执行请记录真实完成与失败、证据来源及 hash，将 P0 缺口交回 ROG 决策。Dot 本次仅 PRE，D20 等实际 Product。
