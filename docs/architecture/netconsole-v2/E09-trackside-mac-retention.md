# E09 · 轨旁 AP 显式 MAC 查询：保留证据，不改变产品默认

**结论：不同拼写合用快照的方案只保留为 TEST 对照，不启用。** 相同捕获时刻下它可以减少重复读库与对象保留，但业务表会显示快照创建时间；合并两个等价 MAC 写法会让第二种写法取到较早的快照和年龄。这是可观察的契约变化。真正不同的 MAC 仍需不同的身份查找；未找到可把所有显式 MAC 都当作一次性任务的产品依据。

基线 `eadaab00865aad903531ccb869d8b6c5d8702d7f`。未更改产品 Python、Vue、配置、缓存上限、禁用开关或持久化层。全部数据由 TEST Repository 生成；无现场设备、业务库、真实数据、Windows 或打包验收。

## 谁在读

- `TracksideApBusinessView.vue:loadRows` 按当前筛选、页码、预期修订请求 `GET /api/rail-transit/trackside-ap-business/rows` → `TracksideApBusinessQueryService.list_rows` → `load_trackside_ap_business_snapshot`。该表显示快照创建时间，可以刷新和翻页。挂载 Vue 实测保留预期修订翻页及陈旧冲突后重新加载。不是“每个 MAC 只用一次”。
- `InfrastructureApResourceView.vue` 明确允许按 MAC 搜索，页码/页大小有监听；`getInfrastructureApResources` → `rail_infrastructure_router.ap_resources` → `InfrastructureApplicationService.ap_resources` → 同一业务查询。站点资源聚合还会按站点范围以 200 为页大小读多页，但不传显式 MAC。此处为源代码调用链，不是 Windows GUI 测试。
- 同一业务表导出沿用原始 `filters.query`；后端 `build_trackside_ap_business_export_snapshot` 把字面量交给快照层，随后才选业务行并回显筛选条件。导出是单个任务，但同一查询可能已经用于表格、再次导出或翻页；不能推断它永不复用。
- 数据快照中的显式身份匹配仅使用严格 `normalize_mac_key`；空、无效或非 MAC 文本仍能作为后续按名称等字段的**字面筛选**。同一合成库中，`02af-0000-zzzz` 是无效 MAC、但确实是 AP 名称，导出命中它；`02af-0000-zzzy` 返回空。两组策略都精确回显原始字符串。不能清空这些输入，更不能把截断或近似 MAC 当成同一个物理设备。

## 同输入、同捕获时刻：资源对照

1 个合成交换机、16 个 AP 和接口，种入真实 Repository 结构及索引。每组先执行 80 个实际业务页查询和 4 次实际导出快照准备（非 XLSX 渲染）。两组复用同一个 SQLite 数据库、同一修订和相同捕获时钟。候选仅使用既有严格归一化结果作为身份条件；数据库绝对路径、局点、项目/维护范围、准确业务修订不变。未加入全局或按请求缓存。

| 每组请求 | 既有策略 SELECT / 构建 | 候选 SELECT / 构建 |
|---|---:|---:|
| 16 个真正不同的 MAC | 1600 / 16 | 1600 / 16 |
| 相同 16 个 MAC，改为大写冒号 | 1600 / 16 | 144 / 0 |
| 再改为 H3C 分隔 | 1600 / 16 | 144 / 0 |
| 同字面重复 16 次 | 144 / 0 | 144 / 0 |
| 同查询第二页 16 次 | 144 / 0 | 144 / 0 |
| 4 次不同字面文本导出 | 525 / 4 | 252 / 1 |

每个 MAC 正好匹配一行；第二页为空但总数仍为 1。另在实际 HTTP 三策略验证了宽筛选可按同一修订翻到**非空、不同的第二页**。统计的是测试连接上以 SELECT 开头的 SQL 语句，不是物理磁盘 IO 或 SQLite 全部工作量。按请求逐项比较完整业务页 DTO 和导出载荷，仅剔除每请求 ID 和执行计时；采样时间、业务修订、年龄、原始筛选、统计、签名与完整工作簿业务段均参与比较。

84 次请求后，垃圾回收并取弱引用：既有策略仍保留 **52 个完整快照**，候选 **17 个**。对应缓存中业务行对象图的可达大小下界约 **3.34 MB → 1.10 MB**。按对象身份去重、不计 mapping proxy 的底层字典或其他快照成员，不是进程 RSS、系统可回收量或长期现场数据。单查询速率/时延不作结论。

另以 65 个**真正不同**的合法 MAC 地址跨过 64 个槽位上限（16 个对应合成 AP，49 个无匹配，不补身份）。从空缓存依次读取，再读最新键、最早键，每组 67 次：两种策略均构建 66 次、6609 条 SELECT、最终保留 64 项，行对象下界均为 4,113,664 字节。第一个键已淘汰而重建；写法归一没有解决真正的高基数问题，64 项也并不是字节上限。

## 不同时刻：实际 HTTP 否决推广

实际创建 TEST FastAPI 服务，接入同一合成源；按 0、15、30、45 秒的偏移依次 GET 同一物理 MAC 的 A、A、B、B 两种合法写法。比较三种策略，其他业务字段逐项一致；生成的请求 ID/运行耗时独立。下表为相对首次请求的**捕获时间和快照内年龄**增量，单位为秒：

| 策略 | A @0 | A @15 | B @30 | B @45 |
|---|---:|---:|---:|---:|
| 既有字面键 | 0 | 0 | 30 | 30 |
| 规范化候选 | 0 | 0 | 0 | 0 |
| 禁用保留对照 | 0 | 15 | 30 | 45 |

第二种拼写原本会重新构建，现在却复用第一次捕获：`created_at`、`runtime_snapshot.snapshot_age_seconds` 和相应诊断的快照时间具有不同含义。相同时钟下业务字段相等不能证明跨时间接口等价；当前 `snapshot_age_seconds` 随快照捕获，不保证每次 GET 都刷新。未扩大 E01 其他入口的 TEST 选项。三种拼写同时读同一局点时，候选只构建一次，仍返回三个独立请求 ID；同 MAC 的 A→B→A 两个局点不混用，修改 A 收光后凭旧修订请求返回 409，后续读取获得新测值。此为云端合成 HTTP，不是现场/Electron 端到端验收。

## 复现和边界

从源码根，使用项目已安装依赖，指定隔离 TEST 数据根（不得指向真实 DataRoot）。例如：

```sh
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0
export NETCONSOLE_COLLECTION_MODE=disabled
export NETCONSOLE_DATA_ROOT="$(mktemp -d)/NetConsole/_runs/e09/fresh" PYTHONPATH="$PWD/src"
mkdir -p "$NETCONSOLE_DATA_ROOT"
python -m pytest -q -s tests/test_v2e_trackside_identity_query_scope.py
python scripts/architecture/run_all.py
(cd apps/desktop_renderer && ./node_modules/.bin/vitest run src/views/rail-transit/TracksideApBusinessView.test.ts -t 'shows snapshot time and sends expected revision for pagination|reloads the first page without an expected revision after stale conflict')
```

冻结时钟和替换缓存策略只存在于 pytest；无新生产开关或依赖。两项挂载 Vue 回归通过，其余 72 项按测试名称未运行，非整套 UI PASS。原轨旁快照/Web/导出及 E08 相关扩展回归 139 通过，1 项 Linux 失败：`test_trackside_business_export_api_uses_owned_artifact_and_supports_cancel` 在 `create_app` 初始化 iperf3 路径时拒绝 linux/x86_64，早于此次读链。未用跳过或伪造工具路径改成 PASS。

最终该分支 E09 **6 passed**（含 302 对照臂业务请求合计，即每臂 84+67，另有真实 HTTP 测试）；架构 **12/12**，Ruff PASS。独立重跑上述基线失败得同一错误。精确计数与对象图下界见同名 JSON。
