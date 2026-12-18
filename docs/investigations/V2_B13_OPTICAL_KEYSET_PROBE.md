# V2-B13：FIT-AP 光衰历史窗口 SQL 探针

状态：**TEST 探针完成；未启用生产续页，未迁移正式库**。基线为 V2-B04 集成提交 `7a1e345c`。范围仅 FIT-AP 的 `optical_history` 有时间范围的读取，不涉及设备接口的 latest-10 光模块历史、AP 处置事件、Radio、LLDP、数据采集、写入或 SQLite 分库。

## 现行契约与窄候选

- `AcRepository.list_fit_ap_history_page("optical", ...)` 以局点与 AP 的 `ap_identity` 双重限定。在两端均提供时，按 `julianday(COALESCE(NULLIF(collected_at, ''), changed_at))` 做含边界筛选，再按该值和 `id` 双降序。不是按展示字段、日期字符串字典序、系统时区或 AP UUID 过滤；AP 光衰与交换机侧继续独立，按旧投影返回。空 `collected_at` 使用 `changed_at`；无效非空时间不补值，比较结果为空而排除。
- 光衰窗口的 COUNT 不是 latest-10。旧查询无此 LIMIT，但内部仍按 changed_at/id 排序，当前计划会生成临时 B-tree。基线索引 `(site_id, ap_identity, side, changed_at DESC, id DESC)` 并非窗口的观测时间索引。
- 候选表达式索引 `(site_id, ap_identity, 原窗口表达式 DESC, id DESC)`。续页键由数据库计算的原生数值时间和 id 组成，先查同刻更小 id，再补更早时间，两个查询在同一只读事务，保留原投影。精确计数使用相同范围和作用域，不再在计数前排序。
- TEST 版本不提供 UI/API 游标，不改变旧 OFFSET 直接跳页。多个客户端请求未绑定同一持久快照，不能用此探针声称并发写入时不会漏行/重现。未测无时间窗口，未提出将它切换至基于日期的游标。

## 复现和差分

安装现有项目测试依赖后，在 checkout 根用 Python 3.13 执行（POSIX 示例）：

```sh
env -u NETCONSOLE_DATA_ROOT NETCONSOLE_RUNTIME_MODE=test PYTHONPATH=src \
  python -m scripts.dev.b13_optical_keyset_probe --rows 100000 --samples 100
```

脚本要求显式 TEST 且开启断言；不接收 SQLite 路径，不允许预设任何业务根。夹具及表达式索引在独有、随运行清理的 TEST 目录下创建，两个数据库都用只读连接查询并核对前后 SHA-256。生产 Repository 执行原查询与字段投影；比较既包含原索引旧 SQL，也包含新索引旧 SQL，最后是新索引加续页/精确计数。固定合成数据包含重复时刻和侧别、错误局点、AP UUID 相同但身份不同、空与无效时戳、相同绝对时间不同偏移、含边界与逆序/无效窗口、异常和有效 JSON、AP/交换机旧侧别净化。1/2/7 条页验证切分同刻记录；50 条页测首场、深页。每次比较完整列表字典/顺序及精确 COUNT，不仅比较 ID。

未测正式数据、Windows/Electron、物理冷盘、并行写读、WAL、索引新增的长期写放大及发布迁移。下一步应先隔离验证使用旧 schema 仅去除光衰 COUNT 的冗余 ORDER BY，再单独评估带旧 Offset 的表达式索引。如果 UI 确认需要连续深页，再设计带范围、站点、身份、查询版本和快照代次的游标，以及更新期间的续页与回退契约。

已有回归定向验证：光衰保留、处置历史、当前/历史保留测试合计 26 通过；探针 Ruff 通过，缺少 TEST 或指定外部数据根分别拒绝，1,000 行烟测通过。完整联跑按集成门槛执行。
