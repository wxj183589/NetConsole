# D17｜杭9/杭10/9001 数据数量与 AC 归属重新核证

固定源码 `4e326890e7ac56a7f28178f9f6d227afa01e189b`。输入为先前隔离的三个局点、12个库副本，按 `mode=ro&immutable=1` 打开，`PRAGMA query_only=ON`；先与原审计 SHA-256 比对，检查完再逐文件比对，12/12 均一致；SQLite 3.50.4，quick_check 12/12，文件内 FK violations=0。引用 SHA 及表数量见 `D17-READONLY-EVIDENCE.json`，无原始 DB 或敏感字段上云。

| 指标 | 杭9（1） | 杭10（2） | 9001（来源不明） |
|---|---:|---:|---:|
| devices 总行 | 800 | 1026 | 1 |
| 普通实体（含 AC） | 117 | 76 | 0 |
| AC（普通之内） | 3 | 3 | 0 |
| FIT-AP | 683 | 950 | 1 |
| fit_ap_ac 关系 | 683 | 950 | 0 |
| AC 子 AP 数量分布（含零子 AP） | 0 / 189 / 494 | 0 / 0 / 950 | 无 AC |
| AP 缺 AC | 0 | 0 | 1 |
| 错实体类型关系/活动 AP 挂退役 AC | 0/0 | 0/0 | 0/0 |
| 同 AC 名字重复组（trim/lower） | 0 | 0 | 0（无关系，不适用） |
| AP 已有组织/区段映射 | 0 / 0 | 0 / 0 | 0 / 0 |
| AP 来源绑定记录 | 0 | 0 | 1 |
| AP 专用管理地址行（现有通用表） | 0 | 0 | 1 |
| AP 端口行 | 0 | 0 | 0 |
| site_profile 行 | 1 | 1 | 0 |
| Dynamic 非元数据业务行 | 0 | 0 | 0 |
| Tasks/History 索引业务行 | 0/0 | 0/0 | 2/2 |

新增核证点：两线各自虽有三个 AC，但仅部分有 AP 子资源，具体是树关系证据，不是 AC 在线率/真实覆盖率。两线 AP 均无组织和区段信息，不能按拓扑自动填造；已有静态快照未含 AP 管理地址及来源绑定，不应成为新架构的必填身份字段。不同 scope 中同名风险仍需按实体 ID 处理，当前无重复样本不能证明名称永久唯一。没有重新研究地址变化、DHCP 或周期。

## 9001 的先前审计纠偏：SUPERSEDES 针对 SYSLOG 的旧“不一致”判断

被更正来源：先前审计 Git 证据 `65c99d044a305f223a9e2357d50099768eeebe10`，`dot/reports/DOT-V2-FOURDB-SCHEMA-RELATION-AUDIT.md` 第30行表格及第32行文字、`dot/datasets/db-fitap-audit/DOT-DB-FITAP-SANITIZED-EVIDENCE.json` 中 9001 的 `history_session_missing_or_mismatch=1`、`history_static_device_missing=1`、`history_static_address_missing_or_mismatch=1`；对应本地旧 `fitap-relations.py` 的 `cross_domain_checks` 查询。历史文件不编辑，D17 是勘误。

**源约束：** `v2_integer_foundation.py:297-318,320-339` 在 `collection_admissions` 和 `collection_history_index` 中明确：

```sql
CHECK((operation='SYSLOG' AND source_id IS NULL AND generation_id IS NULL
 AND device_id IS NULL AND address_id IS NULL AND role IS NULL)
 OR(operation<>'SYSLOG' AND source_id IS NOT NULL AND generation_id IS NOT NULL
 AND device_id IS NOT NULL AND address_id IS NOT NULL AND role IS NOT NULL))
```

sessions DDL（588-594）允许 source/generation 同时 NULL 或同时非 NULL。旧查询 session 联接使用 `s.source_id=h.source_id AND s.generation_id=h.generation_id`；SQL `NULL = NULL` 不是 true。旧 Static device/address LEFT JOIN 未按 operation 限制，于 SYSLOG 空目标也计入 missing。实际 9001 SYSLOG RAW_ONLY 行恰为规定的五个 NULL，而非历史损坏；旧结论三项是假阳性。

本轮独立连接三个副本，逐条以 Python 的 tuple equality（`None==None`）匹配身份和 admission，按业务 scope 判断。具体可复现查询/核证逻辑如下（纯只读）：

```python
sessions = {
    r[0]: tuple(r[1:]) for r in tasks.execute(
      "SELECT session_id,task_id,source_id,generation_id FROM sessions")}
admissions = {
    r[0]: tuple(r[1:]) for r in tasks.execute(
      "SELECT task_id,session_id,operation,source_id,generation_id,"
      "device_id,address_id,role,outcome FROM collection_admissions")}
for row in history.execute(
  "SELECT task_id,session_id,operation,source_id,generation_id,"
  "device_id,address_id,role,outcome FROM collection_history_index"):
    task,session,op,source,generation,device,address,role,outcome = row
    assert sessions.get(session) == (task,source,generation)
    assert admissions.get(task) == tuple(row[1:])
    if op == "SYSLOG":
        assert all(v is None for v in (source,generation,device,address,role))
        # site-scope，Static target 不适用
    else:
        assert (device,role) == addresses[address]
        assert device in devices
        assert (source,generation) in source_generations
        # FIT_AP_OPTICAL 另验 fit_ap_ac AC owner
```

等效 SQL 的 session JOIN 在 scope 字段应使用 `s.source_id IS h.source_id`、`s.generation_id IS h.generation_id`；Static target 检查仅在 `h.operation<>'SYSLOG'` 或该业务实际需要目标时执行。本核验的目标是身份/引用对账，不代表额外 readback/receipt 内容已验收。

**实际结果：** 9001 tasks 2、sessions 2、admissions 2、History 2；SYSLOG RAW_ONLY 1，五字段全部 NULL 共1/1，非 NULL 目标违规0。FIT_AP_OPTICAL OBSERVED 1，其数值目标、address role、source generation、task/session 对应均匹配；但 AP 缺 AC 关系1，确为业务归属缺失。两行全部 task/session/admission 对应2/2，非 SYSLOG 的 Static target/address/source generation 对应1/1；三项原假阳性更正为0。9001 无 site_profile，真实运行用途仍 UNKNOWN；实际 Raw bytes/完整 Product 重启冷读未验证。不得根据纠偏推断库已全面正常，尤其不能凭空创建 AC 或删除 FIT-AP、任务历史。

## 结论与界限

D17 现存数据及错误 SQL 纠偏 PASS；新独立实体 schema 尚未实现 PARTIAL/待ROG批准；实际 Product 及 D20 NOT VERIFIED。未触碰正式数据根、未清理源数据、未运行 DDL。
