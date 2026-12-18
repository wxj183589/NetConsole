# E12 · 复用 Ground Ping 业务投影和错误转换

**生产源码净减 41 行。** 产品初始/回放、实时增量和样本明细保持三个入口，合并的是完全相同的应用层代码，未合并生命周期。

## 变更与未变更

- `GroundUnattendedView`、`GroundPingChart` 和 History V2 适配器仍通过 `apps/desktop_renderer/src/api/groundUnattended.ts` 请求 `/api/rail-transit/ground-unattended/ping-series`、`/ping-series/incremental` 或 `/ping-samples`。不改变入参、权限、局点核验、页和范围默认值、请求头、SQLite、缓存、游标、原始记录读取方式。
- 两个 series 调用在完成**各自**的 Raw Query 后，使用一个共享投影：按现有顺序规范化点、自然秒丢包统计、解析 AP 切换显示、校验 DTO。分页明细仍按原规则投影 items，不引入图表计算。
- 原有三处 `GroundRawQueryError` 转换合为一处：身份冲突返回 409，其他业务查询异常仍为 422 并保留原始失败因果；初始和增量路由原有未预期 500 不掩盖错误。保持同样的 try 块边界与故障顺序。

## 两棵提交树的实际 HTTP 复核

用同一 fixture 造两份等价临时 TEST 输入：SQLite 登记、固定种子时间、原始 JSONL 及独立 WMESH 证据，先运行基线 `8b503f8e7b437ad5fcd79ab3a53db0752fe32a62`，再运行本提交产品。包括主备地址、同一目标身份冲突、窗口两端、重复样本、晚到样本、迟到和重复 AP 切换、缺失/UNKNOWN、合法零 RTT、首屏、增量游标分两页和空页、样本排序及错站。前后保持原有区别：样本/点列表仍显示重复原始记录，自然秒统计仍按已有业务身份去重；晚到记录沿文件游标读取，重取全量时沿时间排序；没有覆盖源数据或补造新的预期行为。

21 个实际请求比较完整 JSON、HTTP status 和请求 ID。固定 Raw Query 时钟，为 middleware 提供确定请求编号并只冻结 series 路由自己的请求编号生成器；**不删任何响应字段**。动态服务耗时响应头不是业务 DTO，不参与 SHA 比较。错误覆盖真实身份复用 409、目标/游标不匹配 422、站点切换 409 以及测试注入内部异常导致的两种 series 500；错误体不泄露原异常消息。精确签名见同名 JSON。

定向界面/接口回归 `groundUnattended.test.ts`、`GroundPingChart.test.ts`、`GroundUnattendedView.behavior.test.ts`、`historyV2Business.test.ts` 共 **66 通过**。相关 Python 回归 **30 通过，4 个旧测试在 create_app 阶段因 Linux/x86_64 iperf3 工具路径不支持而无法跑到接口**；本次新增实际产品 HTTP 测试两臂各通过。架构门禁 **12/12**，Ruff 与 Git 空白检查通过。未连接现场、Windows 或正式库。

## 同口径产品行数

`python scripts/quality/measure_v2_product_lines.py 997037d2 <commit>`。

| 提交树 | 手写生产源码物理行 | 相对产品原始基线 |
|---|---:|---:|
| 原始产品 `997037d2` | 475,710 | 0 |
| E12 父 `8b503f8e` | 489,775 | +14,065 |
| E12 | 489,734 | +14,024 |

测试和文档不计入，生产文件未迁移、隐藏或删除有用路径；不能从这一处净减推断整体减半。

## 复现

将同一 `tests/test_v2e_ground_ping_projection_contract.py` 复制至独立基线工作树（仅复制测试文件），在原与候选源码根分别运行 `PYTHONPATH="$PWD/src" python -m pytest -q -s tests/test_v2e_ground_ping_projection_contract.py`，比较两臂打印的 `E12` 键值。
