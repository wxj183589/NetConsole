# W328-03｜B215/B216 签发与恢复合同审计

状态：**BLOCKED**（合同为 PROPOSED，生产实现和真实故障证据不足）

## 1. 审计对象与集成状态

候选文档位于指定 SHA `3ace269...` 的候选提交历史中：

- `docs/architecture/netconsole-v2/ADR-FIT-AP-ENTITY-AND-EVIDENCE.md`
- `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md`

两份文档分别声明 `PROPOSED / 待独审与总控签收`、`PROPOSED / 待独审，未冻结实施`。它们不在当前 `origin/nc-v2=9d2...` 的文件树中，不能当作已合入的正式合同。

## 2. 分层核对矩阵

| 要求 | 设计文档 | 当前源码 | 测试资产 | 实际通过状态 |
|---|---|---|---|---|
| CONTROL 独立最新签发头 | B216 定义 HEAD/anchor/reserved_through | 没有 `resource_identities` HEAD/anchor 写入者 | 未发现 B215/B216 专项测试 | **BLOCKED** |
| 高水位预留与烧号 | B216 S1–S2、永久 burned 区间 | 当前 `devices INTEGER PRIMARY KEY AUTOINCREMENT`，不是该合同 | 未发现预留强退测试 | **BLOCKED** |
| Static 提交见证 | B215/B216 定义 reserve/static witness | 当前有 Catalog Static publication 原语，但不是资源签发见证 | A189/其他 publication 测试不能替代 | **PARTIAL** |
| HEAD/anchor/Static 一致性 | 文档有前后摘要和发布见证 | 当前无新三者一致性实现 | 未执行 | **BLOCKED** |
| Writer claim/epoch fencing | B216 定义 claim、epoch、root binding | 现有 Catalog guard/launch identity 是可复用原语，不是全局资源签发 gate | 未发现专项测试 | **BLOCKED** |
| Windows 文件身份和锁 | B216 要求 volume/file identity、native guard | `v2_product_abrupt_writer_recovery.py`、`persistent-catalog-launch.mjs` 有既有原语 | Linux 未执行 Windows 原语 | **PARTIAL** |
| 同根接管 | B216 定义停止证明、claim 推进 | 新 claim/epoch 接管未实现 | 未发现专项测试 | **BLOCKED** |
| 跨根 REBIND | B216 定义新 root、旧根撤销和授权 | 未发现新 REBIND 生产入口 | 未发现专项测试 | **BLOCKED** |
| 异常中断恢复 | B216 规定逐窗口恢复 | 当前存在 Catalog/Raw/Task 恢复原语，不含新 CONTROL 记录 | A189 不在当前主线 | **PARTIAL** |
| Raw-first | B215 要求 Raw/receipt 先封存 | `CollectionEngine`/Catalog Raw-first 代码存在 | 相关测试资产存在但本轮未执行 | **PARTIAL** |
| 四库跨库恢复 | 文档明确“不声称 Static+文件+后三库原子提交” | 现有四库机制未接入新 identity intent | 未执行四库对账 | **BLOCKED** |
| 旧 writer 拒写 | 文档要求所有写入口查 claim | 当前没有新 claim 检查点 | 无故障注入证据 | **BLOCKED** |
| 双根同时写入防护 | 文档定义 root binding/REBIND | 当前没有 B215 root authority | 无 Windows 证据 | **BLOCKED** |

## 3. 已有源码原语与合同差距

可复用原语：

- `src/netconsole/backend/v2_product_abrupt_writer_recovery.py:15-110`：Windows writer PID/creation stamp、子进程退出、root native identity 检查。
- `src/netconsole/backend/v2_product_static_publication.py:60-110`：`CREATE_NEW`、flush/readback、文件身份和 publication proof。
- `apps/desktop_electron/scripts/persistent-catalog-launch.mjs:77-83,640-641`：Catalog control directory/volume/file identity 进入启动批准协议。
- `src/netconsole/backend/v2_persistent_catalog.py:1265-1317,3822-3990`：Catalog 生命周期 gate、owner shutdown 和 drain probe。

这些原语只说明现有 Product/Catalog 具有部分 native identity、writer exit 和 publication 保护能力。它们没有实现 B216 所要求的：

- 独立 `resource_identities` 发号头；
- stable decision anchor；
- reserve/finalize/abort 记录；
- 全部 Static/四库写入口共用的 authority claim；
- epoch fence 对旧 writer 的逐提交拒绝；
- 同根接管和跨根 REBIND。

## 4. B216 的整体 CONTROL 回滚边界

B216 明确规定：如果整个受信 CONTROL、独立最新锚和相关链条一起回滚成内部自洽的旧状态，且没有外部信号，单靠本地文件链无法区分“合法旧时刻”和“恶意/错误回滚”。这种情况不承诺自动检测、自动拒写或自动进入恢复；只有操作者报告、可信外部证据或授权撤销才能触发拒写和显式恢复。

这是一个**已写入合同的安全边界**，不是已经解决的回滚能力。对生产的影响：

1. 若产品要求“无外部信号也必须自动发现全盘 CONTROL 回滚”，B216 当前不满足，属于 **FAIL/冻结阻塞**，需要外部单调计数器或可信外部见证。
2. 若接受该边界，产品必须提供明确的 operator recovery 流程、只读隔离状态和审计告警；不能把本地文件自洽误判为最新授权。
3. 任何 `max(id)`、SQLite sequence、旧快照复制或 CONTROL 文件复制都不能恢复写权限。

## 5. 冻结条件

B215/B216 只有在以下内容完成并独审后才可从 PROPOSED 进入冻结候选：

1. 规范化字段、长度/范围、编码和错误码；
2. HEAD、anchor、reserve、Static witness、FINALIZE/ABORT 的确切持久顺序；
3. Windows `CREATE_NEW`、flush、reopen identity、rename/no-replace 和锁的故障注入；
4. writer claim/epoch 与所有 identity/Static/Dynamic/History 写入口的 gate 顺序；
5. 同根接管、跨根 REBIND、旧 writer fencing、PID reuse/ABA 负例；
6. Raw-first 与 identity intent 的四库恢复对账；
7. Product/Electron/Windows 实际执行证据。

在这些条件完成前，不能冻结合同，不能宣布 FIT-AP Schema 可实施，不能以 B215/B216 文档替代生产代码。
