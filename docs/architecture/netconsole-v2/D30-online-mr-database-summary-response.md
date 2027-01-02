# D30 · Online MR 解析数据库摘要 HTTP 契约

D28 的隔离浏览器接口复核发现，实际 GET /api/online-mr/sessions/{session_id}/database-summary 会在已有会话返回解析数据库摘要时产生 500。查询层本来返回 OnlineMrDatabaseSummaryDTO，路由却宣告响应 data 必须是 dict。当前修正仅让 FastAPI 响应契约与该已有 DTO 一致，不改变任何查询、表字段、解析器、参数、权限、局点判定或磁盘数据。

在真实 Desktop TEST API 和产品查询服务中，分别使用有原文但尚未解析的会话、已有最新可读解析库的会话。修正前两组均在该 HTTP 请求失败，修正后均 HTTP 200；以原查询 DTO 全字段对照，分别为 missing 与 ready，JSON 仍为原设计的 ok/data 信封。同一调用核对全部会话文件 SHA-256 无改动。此结果不代表 Windows Electron、生产数据库、路径稳定性或 MR 百万日志整链验收。
