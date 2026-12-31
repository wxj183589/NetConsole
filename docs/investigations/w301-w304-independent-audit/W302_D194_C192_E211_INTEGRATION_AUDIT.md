# W302 D194 / C192 / E211 集成独立审计

状态：**BLOCKED（主线集成核验） / PARTIAL（提交内容审阅）**
审计时间：2026-12-31 UTC
当前主线基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
审计分支：`cw/w301-w304-independent-audit`

## 1. 核验方法

从最新远端 `origin/nc-v2` 建立审计分支，并以只读 remote-tracking ref 获取：

- `origin/codex-C/C192-switch-event-identity`
- `origin/codex-D/D194-trackside-lldp-address-period`
- `origin/codex-E/E211-vehicle-role-window`

对每个分支核对 tip、merge-base、祖先关系、文件差异和测试实现。没有将分支合并或 cherry-pick 到审计分支，也没有修改生产/测试代码。

## 2. 集成状态总表

| 专项 | 远端 tip | 与当前 `origin/nc-v2` 的关系 | 当前主线祖先？ | 审计结论 |
|---|---|---|---|---|
| C192 | `3e1eff44b1f52a6219446c597245ca0c84c1715e` | tip 以当前主线为共同基线继续前进 | 否 | **PUSHED/NOT INTEGRATED** |
| D194 | `d886c07a63b40c1e05f5e894b156f50684dc7cd1` | 分支共同基线为 `2797815a73c1e2777f754f810509a58dcc077c9b`，晚于该点的三次提交未进入当前主线 | 否 | **PUSHED/NOT INTEGRATED** |
| E211 | `889f972deb78d86eb6bfafa9b7831419c057a1e6` | 分支共同基线为 `722534c1c...`，分支上的 role-window 实现未在当前主线出现 | 否 | **PUSHED/NOT INTEGRATED** |

`git merge-base --is-ancestor <tip> origin/nc-v2` 对三者均为 false。没有证据表明提交 patch-id 已由其他提交等价吸收；因此不能把分支报告中的 PASS 当作当前主线集成状态。

## 3. C192：switch event identity

### 3.1 生产改动

文件：`src/netconsole/application/rail_transit/v2_persistent_ac_resources.py`。

`read_ac_switch_over_report` 不再通过 inventory/address/MAC 推断事件时点的 AP MAC，并明确将 `record["ap_mac"] = None`。设计意图是：报告不携带 event-time MAC 时，不让同名 successor 被错误归因。

### 3.2 测试改动

文件：`tests/test_v2_product_runtime_ac_resources.py`。

新增/调整测试覆盖“旧 switch event 不继承同名 successor MAC”。该断言支持防止错误身份归属，但审阅中未见同时验证“可信 event-time MAC 存在时应保留”的正向分支。

### 3.3 独立结论

- 防止 false attribution：**CODE REVIEW VERIFIED**。
- 正向 MAC 保留与信息不丢失：**NOT VERIFIED**。
- 当前主线已集成：**NOT VERIFIED**（实际为否）。
- Product/四库回读：**NOT VERIFIED**；本轮未执行测试，且 pytest 不可用。

### 3.4 集成建议

选择性重放该提交到最新主线后，补充两类 Product 入口测试：

1. 无 event-time MAC：结果必须不使用 successor 的 MAC。
2. 有受核证 event-time MAC：结果必须保留该 MAC，并与原 Task/Raw/History 绑定。

不能用“全部置空”替代身份契约核验。

## 4. D194：trackside LLDP address period

### 4.1 提交关系

分支 tip 包含：

1. `a560c083a28a3ff55cd5fa946d1eb3bbeb354faf`：按 AP address period 限制 LLDP 关联。
2. `2bbeeedb475025421041773036595c19453f793e`：忽略已关闭的历史 neighbor address。
3. `d886c07a63b40c1e05f5e894b156f50684dc7cd1`：对齐 native export anomaly column。

三次提交均不是当前 `nc-v2` 的祖先。

### 4.2 生产改动

文件：`src/netconsole/repositories/v2_persistent_trackside_ap.py`。

改动读取 `management_address_period_schema_present` 和地址周期，并将 LLDP 关系限制到当前开放且被观测的周期；已关闭的中间地址被视为过期，不得继续关联。

这是与 DHCP/地址复用隔离一致的方向，但本审计只证明代码差异存在，不能证明已进入 Product 或对四库写入闭环生效。

### 4.3 测试质量

文件：`tests/test_v2_persistent_trackside_ap.py`、`tests/test_v2_trackside_ap_export.py`。

已有参数化周期测试和导出列断言；前者直接写 SQLite 并调用 repository/query，未形成正式 Product API→业务服务→四库→Renderer 的端到端证据。不能以此作为 Windows 或现场验收。

### 4.4 独立结论

- 地址周期代码意图：**CODE REVIEW VERIFIED**。
- Product 消费者、Raw receipt、History 回读：**NOT VERIFIED**。
- 当前主线集成：**NOT VERIFIED**（实际为否）。
- 建议：在最新主线选择性移植三次提交，先解决冲突，再补 Product 路由测试和地址周期前后代回读测试。

## 5. E211：vehicle role window

### 5.1 生产改动

文件：

- `src/netconsole/backend/v2_cross_source_vehicle_quality.py`
- `src/netconsole/repositories/v2_persistent_rail_base_data.py`

新增 `query_vehicle_role_window` 及 `/api/v2/integer/vehicle-quality/cross-source/role-window`，使用现有 V2 History 读取器、边界 assignment manifest、cursor scope、source status 和稳定合并；没有观察到第二套存储契约。

### 5.2 测试改动

文件：`tests/test_v2_vehicle_role_window.py`。

测试覆盖 API guard、边界/游标/冲突等函数行为，但大量通过 monkeypatch `_read_bounded_page`、`_read_all` 和 `read_vehicle_role_window_assignments` 注入数据。存在 repository 级 SQLite 测试和 HTTP TestClient guard，但没有本轮可证实的四库真实写入→Product 读取→History 追溯闭环。

### 5.3 当前主线差异

当前 `origin/nc-v2` 的 `v2_cross_source_vehicle_quality.py` 没有 `role_window`、`read_vehicle_role_window_assignments` 或 `vehicle-role-window` 标记。E211 tip `889f972deb78d86eb6bfafa9b7831419c057a1e6` 不是主线祖先。

### 5.4 独立结论

- 设计与现有 V2 History 复用：**CODE REVIEW VERIFIED**。
- 真实四库/Product 结果：**NOT VERIFIED**。
- 当前主线可用：**BLOCKED**（功能尚未在当前主线）。
- 建议：ROG 以最新主线为目标选择性迁移，先做冲突解析，再执行真实 backend/Product 测试；不要整分支替换主线，以免带入旧基线文件删除或覆盖。

## 6. 运行与测试限制

- 本审计环境 `python -m pytest --version` 返回 `No module named pytest`；没有执行 pytest。
- 没有执行 Electron、Windows、真实设备、VLAB 或四库 Product run。
- 三个分支中的测试结果不能转写为当前主线结果，也不能转写为 Product/Windows PASS。
- 生产代码和测试代码未被修改。

## 7. W302 结论

三个专项均有可审阅的独立提交，但在当前 `nc-v2` 上均显示 **PUSHED、NOT INTEGRATED**。可供 ROG 选择性 cherry-pick/rebase 的候选是：

1. C192：优先补正向 event-time MAC 保留测试。
2. D194：按最新地址周期语义移植，补 Product 入口和四库回读。
3. E211：移植 role-window API/仓储/测试，补真实 History/跨来源 Product 验证。

在这些条件完成前，本报告不支持“已集成”或“生产验收通过”。
