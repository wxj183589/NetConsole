# V2-B05–B08：隔离四域影子库 v1

这是可运行的四域存储切片，不改变默认产品读写路径，也不迁移真实库。
在 TEST 任务的独占目录中创建四个库，由 `netconsole.repositories.v2_shadow.Shadow` 路由，不接受外部 SQL、表名或文件名。每个文件固定局点 UUID、域和 schema version，打开时核对精确 DDL、局点和版本。

|域|写入来源及可查询结果|不属于本域|
|---|---|---|
|Static|B02 权威域、代次、局点及短整数映射；线路、站点、车辆段、停车场与显式安装证据|不得由 IP 或观测值生成新设备|
|Dynamic|按来源、采集会话、代次、设备/对象、事实类型和解析器版本，从 History 重建最新序号和字段；支持状态、光功率、LLDP、AC、FIT-AP|不代表跨来源最新；不是唯一事实或原始数据|
|Tasks|同一批次和处理阶段的外部回执摘要；接收、持久化、解析和投影分别读取|该库本身不是原始落盘证明；写接收回执不会自动生成持久化回执|
|History|序号、原始对象定位（局点 + SHA-256 + 长度）、原始类型、主备角色、元数据摘要、解析器版本、事实值；不同采样即使内容相同亦分别保留|不存原始 BLOB，不虚构时钟；此阶段尚无历史时间分区|

**写入/重放。** `record` 和 `fact` 在 History 各自使用单库事务；`register_binding` 等写入 Static；`receipt` 单写 Tasks。相同键相同内容返回 IDENTICAL_REPLAY，同键异内容拒绝且回滚。B04 协调器应先取得真实的 Raw 持久化证明，再登记引用并独立确认各域结果；不得用本接口的返回值代替 Raw fsync。索引登记自身不验证外部原始对象，不是全链路完成的证据。没有多库原子承诺。对账后可重复运行 `rebuild_current`；使用单一 History 读快照和独立 Dynamic 写事务，有界逐行读取，重建失败不会发布半成品。

**运行条件。** 需 `NETCONSOLE_RUNTIME_MODE=test`、`NETCONSOLE_ALLOW_PRODUCTION_WRITE=0`、明确且不重叠的活动 DataRoot。影子根必须在此检出的规范 TEST task/run 下且名为 `v2-shadow`，不可预先存在。现有文件、根或 sidecar 不得是链接；文件不得共享硬链接。按独占 TEST 任务的信任模型运行，不支持其他账号或进程在执行期间替换目录。读取使用 mode=ro 及 query_only，不创建缺失库。写使用 DELETE rollback journal、FULL synchronous，不启用 WAL。正常退出关闭连接；官方库和原始文件不在清理范围内。初始化中断且无 ready 标记时拒绝采用；用新独占目录重建，由测试运行目录所有者保留或清理旧候选。不要复制正在写入的数据库族。

**验证。** `python -m pytest -q tests/test_v2_shadow.py`。测试仅使用独立合成证据；不等同于 B12 真实数据验收或生产性能。
