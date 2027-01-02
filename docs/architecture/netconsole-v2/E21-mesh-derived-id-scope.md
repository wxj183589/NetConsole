# E21｜MESH 切换与时间线的派生 ID：对外暴露，但当前不承诺稳定

**结论：保留现有产品实现，不修改主键、导入顺序、发布保护或生产 Schema。** 相同旧物理来源正常追加后，公开响应中的派生整数确实会改变。已检查的现有 Vue 和两张业务报表未发现依赖这些整数做长期定位的用法；不能据此断言没有外部 API 消费者，也不能擅自承诺其稳定或今后可以随意改换。D29 的跨存储可见窗口不在本次范围。

## 实际对照

基线 cee2bf7be8245d072820e315484ccf4733ab6c5e。用隔离 TEST 的两份合成 CT 日志（22/27 快照），实际 HTTP 预览、确认、注册的普通 MESH Worker：A 在空环境用一个 ZIP 一次性导入两份；B 依次用两个 ZIP 导入，分别读第一份的追加前与追加后。测试适配器只代发已注册任务，不等于生产子进程/Electron 或 Windows 验收。各已批准任务在同进程再次调用注册 Worker 均新增 0。

- 两份原始来源 SHA 独立核对；同一 MR、同一毫秒（2026-10-20 03:04:09.004）、同一 radio 和相同前后端对的两次合法 ACTIVE_SWITCH 均存在，各由自己的实际归档字节和 session 区分。按两份原始 SHA 分组分别是 **10/12 个事件、12/14 条区段**。无 AP 对照证据时，保留 unresolved / null，不给设备补身份。没有合并两条相似事件，没有仅按时间、MAC 和事件类别构造 ID。
- 旧来源正常追加后，首个现有 event_id **11→21**、首个已有 segment_id **13→25**。切换真实分页以 page_size=1 逐页直到空页，按顺序拼接与全页逐项一致，且总数保持；timeline 用不同限额核验同样的已排序前缀及完整计数。只证明所测这一类同源重建前后顺序/事实保持，不是跨两次查询同时更新的分页一致性保证。
- 对旧来源追加前后，以及按原始 SHA 对齐的 A/B，除快照派生 ID 与测试只剔除的请求诊断字段外，实际所测切换、timeline、图表事件、建链列表、按现有 Vue 参数选择的真实建链详情逐项等价。真实导出器用 business 模式写 XLSX，逐单元格核对「主链路建链顺序」「主链路切换分析」两张工作表，内容相同，不声称整个 XLSX 容器逐字节相同。这里直接运行生产报告构建器/写入器，不是导出任务授权、恢复或下载验收。
- 完整 A/B 和旧来源前后输出分别计算 SHA，没有从这些完整证据删去 ID。等价断言另保留事实摘要，明确排除派生 event_id/segment_id 和 query_duration_ms/query_id 请求诊断。计数、测试输入、完整与事实摘要在 [JSON](E21-mesh-derived-id-scope.json)。

## 使用边界

| 用途 | 核对结果 |
|---|---|
| 产品 API | switch-events、charts/active-path 的 event_id 与 timeline 的 segment_id 对应明细库 switch_events.id / active_segments.id；两表 INTEGER PRIMARY KEY AUTOINCREMENT，重新派生会删后重插。Python DTO 为 int，没有给出稳定全局身份或 JS 安全整数上限。SQLite 行号为有符号 64 位，当前自动分配为正号；Vue types 为 number（图表兼容 null），不能据此承诺超过 2^53−1 的整数精确性。不同 session/明细库不能靠裸整数互相指认。 |
| 切换页与时间线 | 切换列表按 event_time、id 排序，page/page_size 偏移取页；时间线按 start_time、id 排序并限制返回数。ID 参与同时间排序，也在同一次图表构建内辅助去除同一存储行的重复引用；并非跨请求快照令牌。OpenAPI 路径按 session 读，未提供 event_id/segment_id 查询输入。 |
| Vue | 当前切换表未配置这两个字段为 row-key；会话表用 session_id，链路虚拟列表用 anchor_link_id。点图持有当前事件对象，时间定位用 timestamp，查看建链顺序按 session、radio、时间范围与 segment_sequence。未发现将这两个裸整数持久化为书签、路由或选中项；该结论限于检查过的 MESH 工作台/图表，不涵盖独立 rail timeline 的同名字段或外部调用。 |
| 导出/追踪 | 当前业务报告入口按 session/source 筛选；Excel 切换/证据通过报告自己的 sequence / evidence_id 关联（例如诊断构建 SW0001），不是 HTTP event_id。原始来源详情以 session + source action / 源 SHA 独立区分，不能用 AP 名或呈现时间替代。 |
| 外部兼容 | 现存外部应用若跨刷新存储此整数作外键，观察上确实有悬空或错误命中风险。当前不改接口或 Schema。后续若需要稳定引用，先独立定义版本化选择器、来源身份、原始观察位置/排序边界和不可定位语义；保证同毫秒合法独立记录不被合并，再复验，不能直接用显示字段哈希替换。 |

## 复现

```sh
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 NETCONSOLE_COLLECTION_MODE=disabled
export PYTHONPATH="$PWD/src:$PWD" TZ=UTC
python scripts/dev/check_v2e_mesh_derived_id_scope.py
```

子智能体复用既有原生任务；已续派执行，平台未暴露可独立核对的本轮模型与推理档位。工作在独立分支 dot/e21-mesh-derived-id-scope，无产品修改。

回归：61 项相关 Python（其余 90 个未选择）、97 项 Vue 已有实装用例，架构门禁 12/12、零豁免，Ruff 通过。
