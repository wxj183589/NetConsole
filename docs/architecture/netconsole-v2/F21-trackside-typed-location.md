# F21 / T07｜车站、车辆段与停车场：纠正同名光衰重计

在基线 cee2bf7be8245d072820e315484ccf4733ab6c5e 的隔离合成局点复现：组织和轨旁台账能区分同名车站与车辆段，但 HTTP 上线概览和 XLSX 先按显示名汇总光衰，再把汇总值赋给两个节点。只有车站一个异常 AP，原概览却在车站和车辆段各列 1，合计 2。真实 XLSX 的「当前异常光衰」仅有一个 AP，因此还与同一工作簿的概览矛盾。

## 此次改动

- HTTP 上线概览与业务 XLSX 共用原有光衰判定和 AP 去重，现按实际报告范围内的有效稳定站点 ID 分组；不改轨旁业务明细、在线/离线规则、过滤参数、规划表、工作簿布局、设备身份或原始收光值。
- 仅对**无绑定证据的旧行**，显示名能在当前报告范围中**唯一**对应已有站点时，才作名称回退。明确给出坏 ID、ID 不在报告范围、当前投影报冲突/不明，或名称匹配多个节点，都保留「未归属」，且计入总数。坏 ID 不能当成无 ID 再按名称猜测。此逻辑不写回组织或工程数据。
- 同名筛选保持原定义：按「同名地点」选择该名称下两组，不意味着共用工程 ID。历史规划表的 mode + station_name 唯一约束未改。合成规划行采用唯一编号标签，台账和组织仍按实际同名验证。

## 实际验收

| 合成节点（组织种类） | 规划 / 实际在线 / 未上线 | 光衰异常，修复前→后 |
|---|---:|---:|
| 同名地点（车站） | 2 / 1 / 1 | 1→1 |
| 同名地点（车辆段，与上行不同 stable ID） | 1 / 1 / 0 | 1→0 |
| 试验停车场（停车场） | 1 / 0 / 1 | 0→0 |
| 空置停车场（停车场，无绑定设备） | 0 / 0 / 0 | 0→0 |
| 合计 | 4 / 2 / 2 | **2→1** |

- 实际基础资料组织 HTTP 按 uid 返回三种类型，同名交换机也分别绑定自己的 uuid。轨旁明细区分三个物理 AP，异常筛选只返回车站。同名筛选命中两个节点；仅空场零条明细；错误 expected_site 返回 409。
- 真实 HTTP 注册导出，执行实际专用 Export Worker，再以 Worker 真实完成事件收口。下载文件与 Worker 产物字节一致；全量、同名筛选、仅空场三份 XLSX 独立用 openpyxl 读回。验证概览、合计、两侧收光、三条明细、唯一异常 AP：车站的 AP 侧 −22.50 dBm 和交换机侧 −9.00 dBm 不互相覆盖；同名选择为规划 3、上线 2、未上线 1、光衰 1；空场导出保留规划零，不造 AP 行。测试适配器代发任务，不等于生产子进程、Windows/Electron 或 Excel/WPS 原生打开验收。
- 另测旧唯一名称回退、同名歧义、显式无归属、错 ID 和同 AP 去重。不访问现场、真实线路库、用户电脑、正式 DB 或网络；不能代替真实线路复核。

## 回归和复现

```sh
export NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 NETCONSOLE_COLLECTION_MODE=disabled
export PYTHONPATH="$PWD/src:$PWD" TZ=UTC
python -m pytest -q tests/test_v2f_typed_trackside_acceptance.py
python scripts/architecture/run_all.py
```

既有 SERVER 启动分支的三个测试在 Linux x86_64 遇到 Windows 工具解析限制，未到此次变更：test_trackside_business_export_api_uses_owned_artifact_and_supports_cancel、test_stable_nodes_multiple_projects_and_exact_device_projection、test_ap_runtime_context_core_serves_distinct_client_processes。新验收用明确 TEST 模式；真实 Worker 的协议和工作簿链路实测通过，不能以此替代这三项。独立分支 dot/f21-typed-trackside-acceptance，复用既有原生子智能体，平台未暴露可独立核实的本轮实际模型档位。

最终相关回归：167 项通过、上述 3 项未验；架构门禁 12/12、无豁免；新增测试 Ruff 通过。
