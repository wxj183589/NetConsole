# W299｜FIT-AP 身份与地址复用测试报告

| 项目 | 值 |
|---|---|
| 基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w298-w300-test-hardening` |
| 新增测试 | `tests/test_w299_fit_ap_product_identity_contract.py` |
| 生产代码修改 | 0 |
| 当前状态 | PARTIAL；Product 测试候选已准备，执行受 pytest/Windows 环境限制 |

## 新增 Product 级场景

测试复用 `test_v2_product_fit_ap_discovery.py::discovered` fixture，从隔离 V2 Catalog/Product `TestClient` 入口执行，不直接调用 Repository 作为完成依据。

### 1. 两个不同设备复用同一活动 IP

- 先通过 Product `/collect` 和 `/register` 登记第一个 FIT-AP。
- 生成不同名称、MAC、序列号但相同 IP 的第二个 AC 观察。
- 通过 Product `/register` 提交第二个观察。
- 预期 HTTP 409；四库快照不得因注册失败发生变化；只有一个未退役 FIT-AP；不得创建 `device_replacements`。

该场景验证了“IP 是地址观察，不是设备身份”，并覆盖失败操作不能污染 Static/ Dynamic/Tasks/History 的产品边界。

### 2. 缺少 predecessor 证据的换机

- 先登记旧设备。
- 使用不同 MAC、序列号和新地址生成替换观察。
- 只提供 `retired_device_id`，不提供旧地址、MAC、序列号等完整 predecessor 证明。
- 预期返回 `replacement_confirmation_required`，旧设备仍未退役、四库不发生替换提交、没有 replacement edge。

该场景禁止系统仅凭名称、位置或 IP 猜测换机关系。

## 既有测试复用

- `tests/test_v2_product_fit_ap_discovery.py`：Product 采集、注册、DHCP 改址、活动地址冲突和 Raw receipt。
- `tests/test_v2_fit_ap_retired_dhcp_replay.py`：显式退役、替换确认、位置继承及历史 Raw 回放。
- `tests/test_v2_persistent_fit_ap_resources.py`：Current/Facts/History/Raw binding。
- `tests/test_fit_ap_identity_reconciliation.py`：MAC/序列号冲突的底层规则。

本提交没有复制 Repository-only 断言；新增测试专门验证 Product 入口在同 IP 和证据不完整时的行为。

## 验证状态

| 检查 | 结果 |
|---|---|
| 当前源码 SHA | VERIFIED：`9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 测试源码语法 | 待执行 `python -m py_compile` |
| pytest 定向执行 | BLOCKED：当前 Cloud Python 未安装 pytest |
| Windows native publication recovery | NOT VERIFIED；保留原有 `skipif(os.name != "nt")` 约束 |
| 真实 DHCP/AC 输出 | NOT VERIFIED |
| 真实四库/Raw 现场对账 | NOT VERIFIED |

## ROG 执行命令

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_w299_fit_ap_product_identity_contract.py `
  tests\test_v2_product_fit_ap_discovery.py `
  tests\test_v2_fit_ap_retired_dhcp_replay.py `
  tests\test_v2_persistent_fit_ap_resources.py
```

Windows 环境还应单独执行 `tests\test_v2_fit_ap_dhcp_publication_recovery.py`，不能删除其平台 skip，也不能用 Linux 合成测试替代实际 writer exit 验收。
