# D19｜NetConsole V2 Golden 数据资产扩充

**状态：PASS（本轮真实输入、脱敏样本及可执行 Parser/源关系核验）；整体覆盖 PARTIAL；Product/四库验收 NOT VERIFIED（等待 ROG D20）。**

- 固定生产源码：`4e326890e7ac56a7f28178f9f6d227afa01e189b`（D13 同版本）。既有证据 Git 提交 `97bfdbe006ca88761f0152bad69cf3d432ebd5d1`。不改 nc-v2/main/nc-v1。
- 通过 Git 对象直接读取前期 manifest 和 20 份样本，与本机文件字节、manifest SHA-256 逐件核对。14 个 G0 专项 WMESH 字段及修复后 hostname/年份/offset 断言全部通过；6 个 G1 回查原始只读 V1 状态对、record ref、源库 SHA 与实际 MAC/SN/AC 一致性，禁止外推 DHCP、有效期或换机。本轮不开展地址周期研发。
- 新增 20 个真实脱敏小样本：**G0 5、G1 15；累计 G0 19、G1 21、G2 0**。D13 的 9,693 条逐条 Raw 复测证据仍是单独证据，不重新计算为 9,693 个 Golden 文件。
- 全程使用既有隔离数据：主执行核对 18 个源文件前后 SHA 不变；WMESH 补充执行使用已有索引/Raw，独立验证源文件 SHA 未变；D18 交叉关联使用 9 个源库/Raw 容器再次核对前后 SHA 不变。三个执行集合有重叠，不相加作为独有资产数。源库 SQLite mode=ro/immutable/query_only，未修改生产数据、未重新扫描 E:\1、未上传完整原始报文、日志、数据库、设备名、实际 MAC/IP、凭据。
- D18 同源锚点：6 例 offline，D19 3 条同记录精确匹配、另增 3 条 D18 选择的真实 G1（5/6 有现存原始容器+解压内容+字节切片 SHA/行偏移，全部重新核对；另一条 DB-only 不虚报 Raw）。

## 1. Golden 覆盖矩阵

| 领域 | 前期 | 本轮新增 | 证据与边界 |
|---|---:|---:|---|
| H3C RFC3164/WMESH | G0 14 | G0 2 | 两线真实 MESH_ACTIVELINK_SWITCH PARTIAL：新 peer 缺失、前一 peer 存在、OLD missing=false，保留设备协议 NA_0000-0000-0000(0) 字面 sentinel。Parser 前后 field parity。 |
| 离线 MESH Parser | 无独立小样本（已有 D10 整文件计数） | G0 3 | 杭9真实 Active、原始拼写 Standy→STANDBY、LinkCnt=0；样本是原始 header+record 最小片段（记录原始两个偏移，非相邻不宣称连续）。本机原始/脱敏解析一致。Local/peer 不互换；零链路不进入有效链路，但单独 zero observation 可复核。 |
| AC/FIT-AP 实体与归属 | G1 6（历史地址变化，冻结保留） | G1 2 | 两线 V1 ac_fit_ap_resources/ap_entities/devices 实际同 AC 两个 AP；AP 主体未出现在普通 devices 表；直接 source SQL 推导 G1，不等同 V2 新 Schema 已实现、也不是 AC 命令 Raw。 |
| 在线 MR | — | G1 4 | 两线 peer alias cardinality=0；local=0/1/2；不得以 local 替 peer。实际事件时身份 UNKNOWN。 |
| 离线 MESH 关系 | D15 统计/举例 | G1 9 | 杭9 ambiguous duplicate、unresolved no alias、matched topology missing；杭10 blank-reason unresolved、matched 缺站点/拓扑。D19 自己重读 6 条；D18 不同原始行中补充具 Raw 锚的 3 条，共 9。Matched 只是已存状态，关系/拓扑仍 UNKNOWN。 |
| Raw/Facts 历史投影 | D13 9,693 证据 | G0 中 2 条追加 | 两种旧行布局在这 2 条 PARTIAL 样本上 4/4 通过；无可信 Raw 或篡改 Raw 拒绝。合成行 ID 仅验证生产函数，非真实 Product Facts。 |
| RFC5424 | 未核证 | 0 | 既有指定真实样本范围没有可追溯真实 RFC5424，故不造 G0；不把测试夹具当现场。NOT VERIFIED。 |
| AC `dis wlan ap all`、在线 MR 原始协议 | 尚无可核证 Raw 样本 | 0 | G1 是实际库关系证据，不是 Raw Parser 接管；后续由 ROG 提供安全摘录，记录原始 SHA 和行偏移。 |
| Product / 四库持久化、重启冷读 | 0 | 0 | G2=0；NOT VERIFIED，等待 D20 授权及 ROG 实际 VLAB 结果。 |

## 2. Expected 字段定义

G0 新样本的 manifest `verified_fields` 为固定 SHA 的真实解析/脱敏解析共同可证字段：Header 的 hostname/显式年/时间文本（非绝对设备时间）、WMESH family/type/state、old flag、RSSI、数量和 reason、是否有新/旧 peer；MESH radio、状态原字/规范值、LinkCnt、持续时间、双端 metrics、噪声/信号、样本/建链时间的无 offset 文本、记录与 zero 数、issue severity。字段 absent 保留 null；局部别名跨样本不可用于物理实体合并。H3C 原始 sentinel 精确保留；若将其改成带任意前缀的零 MAC 文本会误变 PARSED，因此脱敏不允许修改协议 sentinel。MESH 最小片段只保留必要 header + record；真实字节 SHA、源文件 SHA、源码 SHA、行及解压偏移都在 manifest。

G1 新样本 `verified_fields` 为直接观测源关系：AC 父子、AP 普通设备表排除、源关系字段一致；OEM/物理设备真实编号不发布。在线/离线历史样本只核证已存状态、reason presence、当前 alias cardinality、站点/section/radio 是否存在、peer 与 local 区分。不证明当前 alias 对历史时刻有效，也不推断历史 AP/Radio/位置/身份。缺失 reason 为 null/EMPTY 分类，而不是编造原因；角色多义不强行匹配。

所有 manifest 条目明确 `unknown_fields`、`limitations`、可追溯原始原件或记录摘要、脱敏样本 SHA、适用 parser/验收合同。G1源关系为本机真实数据库 re-read 存证，单独 replay 不声称可重新接触原始库。

## 3. ROG 使用说明

1. 核对本清单 `D19-SHA256SUMS.txt` 与独立 branch SHA。G0/G1 原始数据不可修改，源关联使用 hash 及引用，禁止按样本假身份修改正式业务库。
2. 在自有隔离 test worktree 使用字节不变的样本，运行以下可执行脚本（源码路径须自行核实实际 git commit）。  
   `py -3.13 -B D19-REPLAY-CHECK.py --source-root <固定源码src> --dot-repo <含前期Git对象的Dot仓库>`。脚本只解析脱敏样本、校验 SHA 与 Expected，无 DB 写入。实际运行结果：新 G0 Parser 5/5、G1 脱敏投影字节与结构 15/15、WMESH PARTIAL 旧 Facts 行布局 4/4、既有 20 Git blob SHA 与其 G0 Parser 通过。独立脚本对 G1 的原始行真实性不重新宣称，真实数据查证证据见 manifest。
3. D17 公共契约由 ROG 决策：FIT-AP 与普通设备必须物理分表，AC 子资源拥有稳定紧凑整数身份，不用历史 IP 做实体主键；G1 两个 AP 同父设备做 Catalog/AC API 正向检查，普通 device list/CRUD 禁止操作 FIT-AP；负向 dangling ID/错误 ownership 不得偷偷成功。禁止借这些观察恢复混建模型或改变公共四库契约。
4. 对 MR/MESH G1 样本：按 peer/local 各自产生 candidate，不凭 local 替 peer，缺少 event-time 证据必须 UNKNOWN；保持 ambiguous 与缺失 reason，分开“匹配状态”“关系已核证”“拓扑已核证”。原始 Raw 保留、Facts 不伪造历史、History 重启冷读复核，异常流程 Task终态一致。
5. ROG 在独立 VLAB 使用实际 Product 入口完成 Raw/Facts/Current/History/Tasks 四库落地、Raw receipt hash、正常停止、进程释放、新进程重启与历史冷读后提交实际证据。仅 ROG 可授权 G2。D20 未执行。

## 4. 文件

- `D19-GOLDEN-MANIFEST.json` 见机器可读 counts（累计 40 条样本: G0 19, G1 21，G2 0；其中前期20条引用、新增20条）
- `samples/` 20 个独立脱敏 fixture
- `D19-REPLAY-CHECK.py` 可复跑脱敏验收，和 `D19-SHA256SUMS.txt` 字节级 SHA
- 本机 private 原数据派生脚本 `derive-d19.py` / `add-wmesh-partial.py` / `finalize-d19.py` 留存隔离 evidence，仅用于原始数据再核证，不属于 Git 交付；不含源凭据，不将真实原件入 Git。
