# Phase C｜15 Storage V2 Technical Direction

状态：`PASS`（方向设计）；本轮不实施 V2 迁移

## 方向原则

V2 先解决 authority、生命周期和启动关键路径，不以更换 SQLite 或引入新数据库作为默认答案。任何迁移都必须在授权开发隔离根执行，具备 manifest、hash、integrity check、foreign key check、业务对账、回滚引用和重启验证。

## 建议的分层

1. **Registry / manifest 层**：记录物理路径、owner、authority、分类、版本、producer、consumer、保留和回滚策略；源码访问必须能回溯到 store 或显式工具声明。
2. **Operational current 层**：devices current、Ground current/control/session、LLDP incidents、Probe Facts identity/ingest ledger；只保留重启和当前业务需要的权威状态。
3. **Historical fact/trend 层**：Ground events/deltas/reconciliations、Probe minute facts、MESH/Online MR measurement；按表归属和 retention 管理，不把整库一刀切。
4. **Raw/artifact 层**：Ground raw、Quick Ping segments、MESH raw、Online MR raw；保留原始证据与来源身份，不以 parsed DB 存在就删除。
5. **Derived/index 层**：MESH catalog/aggregate、Online MR session catalog、查询 projection；必须带 source revision/fingerprint、schema/parser version 和 rebuild 状态。

## 启动性能方向

### Quick Ping

- SQLite run index 作为列表/恢复候选入口；
- manifest 仅扫描 active/incomplete 或 index 明确缺失的候选；
- completed manifest 的校验/整理移到受控 housekeeping；
- 任何回写都要有计数、锁等待、失败状态和幂等证明；
- 不在本轮直接删除或压缩 raw/manifest。

### Online MR

- 建立按 site/MR/time/status 的 session catalog；
- metadata 仍是事实来源，catalog 是可重建索引；
- first page 使用 storage-level cursor，不再先读完整目录再 Python slice；
- catalog revision 与 raw/parsed 状态不一致时显示 stale/rebuild 状态，不静默编造结果。

### MESH

- 以 source fingerprint/revision 做增量 catalog 更新；
- 首页只消费上次确认 ready 的 catalog；
- backfill 低优先级、可取消、可重试，并返回 freshness/index status；
- source detail、aggregate 和 catalog 的事实/派生边界继续保持，不能把 aggregate 当作不可恢复 authority。

### Database/Ground

- 保留当前 SQLite 与 schema migration contract；
- 依据 schema version、compatibility result 和 migration manifest 判定是否需要昂贵 backfill；
- 把正确性检查与可推迟的派生索引维护分开，但不能跳过现有完整性/安全门禁；
- 用现有 stdout JSONL profile 与 SQL profile 统一 correlation，记录锁等待和阶段状态。

## 推进顺序

1. 先为 Quick Ping、Online MR、MESH 添加隔离 catalog/recovery benchmark 和 parity fixtures；
2. 再在兼容适配层实现只读 candidate 查询，旧路径保留；
3. 通过数据计数、source identity、时间范围、查询结果和失败状态对账；
4. 最后才考虑开发环境的可回滚切换；
5. 生产或正式 Dev Authority 的切换必须另行授权，不属于 Phase C。

本方向不授权 schema drop、全量复制真实数据、清理历史 raw、压缩、删除或新增运行时数据库依赖。
