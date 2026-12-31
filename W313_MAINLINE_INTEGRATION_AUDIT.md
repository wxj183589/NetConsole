# W313 最新主线集成审计

状态：PARTIAL  
远端主线：`origin/nc-v2`  
当前远端 HEAD：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
本地审计 HEAD：同上（独立分支创建自当前远端）  
历史参考 SHA：`be6704d1500ffb2ed28eccae52a3dc32523bb413`

## 1. 基线核对

`be6704d...` 存在于本地对象库，但不是当前远端 `nc-v2` 的 HEAD，也不是 `origin/nc-v2` 的祖先；相反，`origin/nc-v2` 是该对象的祖先。`be6704d...` 后面包含 A188/B214/C193/D194/E211 相关提交，但没有任何远端主线 ref 指向它。因此不能按用户提供的历史 SHA 直接判定这些成果已经进入主线。

本次审计从 `9d2b351...` 新建 `cw/w313-latest-mainline-audit`，审计期间再次 fetch 后远端 HEAD 未变化。根工作区和其他 worktree 均未修改。

## 2. 集成状态矩阵

状态定义：

- **PUSHED**：任务分支在 GitHub 上可见。
- **MERGED**：原始提交或明确的合并提交进入主线历史。
- **INTEGRATED**：`git cherry` 证明主线已有 patch-equivalent；不代表原始 SHA 被合并。
- **VERIFIED**：在当前主线重新执行并取得相应证据。本轮没有执行 Product/Windows，所以不能给出 VERIFIED。

| 工作 | 远端分支 tip | 当前主线集成结论 | 当前主线生产/测试内容 | 重跑结果 | Windows 原生证据 |
|---|---|---|---|---|---|
| A187 三源显式停止冷恢复 | `f11707f2832412bf2d483333f40ddc6e1230e976` | **PUSHED + INTEGRATED（等价 patch）**；原始 SHA 未 merge | 主线生产等价提交 `9d2b351...`；相关测试等价提交 `3b7374d...` | 本轮未重跑，NOT VERIFIED | 仓库文档有历史受管证据，但未在本轮当前 SHA 重验 |
| A188 Offline MESH 精确停止 | `bbc7a2c52a02ad82f601caad2d8f61f2f7966803` | **PUSHED，未 INTEGRATED**；`git cherry` 4 个 `+` patch | 生产改动包括 `v2_local_mesh_log.py` 等，测试含 `tests/test_v2_local_mesh_log.py`；均不在当前主线 | 未执行，NOT VERIFIED | 未提供当前主线 Windows 证据 |
| B214 FIT-AP 跨设备同 IP 隔离 | `f720ceecaf765eff3f861914e85b0264c59ff75d` | **PUSHED，未 INTEGRATED**；5 个 `+` patch | `v2_persistent_fit_ap_resources.py`、`v2_persistent_ac_resources.py` 等生产改动和 `tests/test_v2_fit_ap_cross_device_address_replay.py` 均在分支，不在主线 | 未执行，NOT VERIFIED | 未提供当前主线 Windows 证据 |
| C192 AC 历史切换身份 | `3e1eff44b1f52a6219446c597245ca0c84c1715e` | **PUSHED，未 INTEGRATED**；1 个 `+` patch | `v2_persistent_ac_resources.py` 与 `tests/test_v2_product_runtime_ac_resources.py` 的分支改动未进入主线 | 未执行，NOT VERIFIED | 未提供当前主线 Windows 证据 |
| C193 FIT-AP 当前详情身份 | `e22fa7468efa43c06b2576f8afa6a51c0a3d4fa1` | **PUSHED，未 INTEGRATED**；4 个 `+` patch | 分支含 `v2_persistent_fit_ap_resources.py`、`v2_persistent_ac_resources.py` 和 discovery/trackside tests | 未执行，NOT VERIFIED | 未提供当前主线 Windows 证据 |
| D194 轨旁 LLDP 地址代次 | `d886c07a63b40c1e05f5e894b156f50684dc7cd1` | **PUSHED，未 INTEGRATED**；3 个 `+` patch | `v2_persistent_trackside_ap.py` 及 `tests/test_v2_persistent_trackside_ap.py` 等分支改动未进入主线 | 未执行，NOT VERIFIED | 未提供当前主线 Windows 证据 |
| E211 跨换装历史查询 | `5e607bab1ce0ac363b1fbea2f0d31bf57372bd49` | **PUSHED，未 INTEGRATED**；2 个 `+` patch | `v2_cross_source_vehicle_quality.py`、`v2_persistent_rail_base_data.py`、`tests/test_v2_vehicle_role_window.py` 未进入主线 | 未执行，NOT VERIFIED | 未提供当前主线 Windows 证据 |
| F200 H3C Parser/旧 Facts 兼容 | `08dfcde6c284d0f890cc415b8d18603c0337c3d6` | **PUSHED，未 INTEGRATED**；3 个 `+` patch | `protocols.py`、`syslog_facts_parser.py`、history/repository 和 `tests/test_v2_h3c_syslog_upgrade.py` 未进入主线 | 未执行，NOT VERIFIED | 不能用历史 G0 证据替代 9,693 条复测 |

这些结论来自当前 worktree 的：

```text
git cherry origin/nc-v2 origin/<branch>
```

`-` 表示 patch-equivalent 已在主线，`+` 表示当前主线没有对应 patch。原始分支不是主线祖先时，不将它写成 MERGED。

## 3. F200 重点核验

### 3.1 当前主线的可复现行为

当前 `src/netconsole/services/local_network_services/protocols.py:248-268` 能处理一般 RFC5424 和无年份 RFC3164，但对 H3C 形式：

```text
<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready
```

本轮直接调用当前主线 `parse_syslog_record` 得到：

```text
format=rfc3164
timestamp=Dec 21 17:18:50
hostname=2026
app_name=DOT-HOST %%10WMESH/5/MESH_LINKUP
message=ready
```

这不是 F200 目标语义：四位年份被当成 hostname，H3C host 与 WMESH tag 未被拆分为期望字段。该行为是当前主线的可复现代码证据，建议登记为 ROG 的 P1 集成缺口；本轮不修改代码。

### 3.2 各项要求的状态

| 要求 | 当前主线 | F200 分支 | 结论 |
|---|---|---|---|
| RFC3164 年份与 hostname | 当前主线存在上述误拆 | `protocols.py` 增加证据化 H3C 年份识别 | 主线 NOT VERIFIED，F200 未集成 |
| RFC5424 | 当前通用解析正则存在；本轮数字 hostname 样例可返回 `1234` | F200 未改变该主路径 | CODE VERIFIED，产品回归 NOT VERIFIED |
| 数字 hostname | RFC5424 样例可识别为 hostname；RFC3164 H3C 年份位置会冲突 | F200 只对明确 H3C header 扩展 | 需分别回归，不能用一类样例代表全部 |
| WMESH 类型识别 | `wmesh_event_parser.py:7-105` 有 WMESH family/type 识别 | F200 修复上游字段拆分及旧 Facts projection | parser 存在，但 H3C 当前上游字段失真，E2E NOT VERIFIED |
| 原始 Raw 保留 | 当前 parser 返回原始 `raw` 字段，Syslog Raw owner/receipt 代码存在 | F200 继续要求 verified payload | CODE VERIFIED，实际 Raw 对账 NOT VERIFIED |
| 旧 Facts 冷读兼容 | 当前主线没有 F200 的 `matches_verified_syslog_fact(... verified_payload=...)` 改动及 upgrade test | F200 新增 `tests/test_v2_h3c_syslog_upgrade.py` | NOT VERIFIED / 未集成 |
| 9,693 条真实报文复测 | 仓库中未找到 `9693`/`9,693` 全量结果或可回读证据 | F200 分支测试是合成/夹具冷读测试，不是该全量报告 | NOT VERIFIED |

明确：即使存在 14/14 G0 记录，也只能说明 G0 子集；本报告不将其扩大为 9,693/9,693。

## 4. Windows / Electron 证据

当前仓库 `docs/development/V2-Takeover-Gaps.md` 保存了多个历史受管 Backend、Electron 烟测和 Windows 隔离 SQLite 记录，例如 G026、D176–D184、E195–E198、A175、F181 等。但这些条目绑定各自历史 SHA 和证据目录，本轮没有在 `9d2b351...` 上重新执行，也没有从远端取得新的结果文件。因此本审计将它们标为“历史文档证据”，不标记当前主线 VERIFIED。

本轮没有 Windows 主机、真实 Electron 宿主、真实设备或 9,693 报文复测环境；Linux/静态源码不能替代这些层级。

## 5. 结论

- A187/F199 的等价 patch 已在当前主线，不重复开发；原始分支 SHA 不等于主线合并 SHA。
- A188、B214、C192/C193、D194、E211、F200 当前仍是 PUSHED/未 INTEGRATED，必须由 ROG 处理集成冲突并在新主线重跑。
- F200 不是抽象风险：当前主线 H3C 带年份 RFC3164 样例已经能复现字段误拆；但是否影响 9,693 条真实报文仍必须用真实样本复测。
