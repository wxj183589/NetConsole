# W303 VLAB Golden 重放独立审计

状态：**BLOCKED / NOT VERIFIED**
审计时间：2026-12-31 UTC
审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
审计分支：`cw/w301-w304-independent-audit`

## 1. 结论先行

在当前 `nc-v2` 和可访问的远端引用中，没有发现可执行的 VLAB G0/G1 Golden package、Expected manifest、不可变原始数据摘要或 Product replay 运行记录。因此本轮无法验证：

- G0/G1 expected 是否存在且已核证；
- 正式 Product 入口是否消费 Golden 数据；
- Raw/Facts/Current/History 是否逐条对账；
- 重放是否可重复、幂等并保留原始证据；
- Golden 结果是否来自当前主线。

该结论不是对 ROG 尚未提供的 VLAB 资产作负面判断，而是当前仓库证据不足的明确分类。

## 2. 当前仓库资产盘点

| 资产 | 发现 | 状态 |
|---|---|---|
| `tests/golden/README.md` | 说明稳定 Golden snapshot；当前列出的范围为 `device_inventory/` | CODE VERIFIED |
| `tests/golden/device_inventory/README.md` | H3C Comware7/9 与 ZTE 的 inventory synthetic/redacted 说明 | CODE VERIFIED |
| `tests/golden/device_inventory/h3c_comware7_synthetic.json`、`h3c_comware9_synthetic.json` | 设备 inventory 解析契约；标注 synthetic，不是 WMESH/MR VLAB Golden | CODE VERIFIED |
| `tests/fixtures/ground_unattended/h3c_mr_syslog_3cd.txt` | H3C WMESH 合成 fixture | FIXTURE AVAILABLE；不是 Golden Expected |
| `src/netconsole/services/online_mr/offline/replay_engine.py` | 存在离线 replay 实现 | CODE AVAILABLE；未发现 VLAB manifest/运行证据 |
| `scripts/dev/replay_raw_capture.py` | 存在开发回放脚本 | TOOL AVAILABLE；不是 Product Golden run 证据 |
| G0/G1 目录、manifest、digest | 当前仓库搜索未发现相应 package | NOT AVAILABLE |
| VLAB/G0/G1 远端分支 | `git ls-remote` 未发现明确 VLAB/golden/G0/G1 replay head | NOT AVAILABLE |

已有 G evidence 分支（G027–G034 等）属于非主线远端工作引用，且未提供本轮可核验的当前主线 VLAB Golden manifest；不能代替 Product replay evidence。

## 3. Golden 重放所需证据矩阵

| 验收环节 | 所需证据 | 当前状态 | 阻塞原因 |
|---|---|---|---|
| G0 输入 | 原始文件/帧、来源、设备身份、采集时间、SHA-256 manifest | **BLOCKED** | 未发现 G0 package |
| G0 Expected | 每个来源/事件的已核证 expected、版本、允许误差 | **BLOCKED** | 未发现 expected manifest |
| G1 输入 | G1 增量/异常/多源样本及不可变摘要 | **BLOCKED** | 未发现 G1 package |
| G1 Expected | 对异常、缺失、失败、恢复的核证结果 | **BLOCKED** | 未发现 expected |
| Product 入口 | Electron/Product API 的明确启动命令和 run id | **NOT VERIFIED** | 没有本轮 Product run |
| Raw | receipt、Task/Session/Generation、原始摘要和写入状态 | **NOT VERIFIED** | 无 Golden run 对账 |
| Facts | parser 版本、字段结果、失败保留 Raw 的关系 | **NOT VERIFIED** | 无 Golden run 对账 |
| Current | 成功/失败对 Current 的保护及版本/代次 | **NOT VERIFIED** | 无 Golden run 对账 |
| History | 可按任务、来源、时间和证据回放 | **NOT VERIFIED** | 无 Golden run 对账 |
| 重复运行 | 相同 manifest 的幂等/去重/游标结果 | **NOT VERIFIED** | 无重复 replay 记录 |
| 证据完整性 | run log、环境、构建 SHA、数据库摘要、失败/跳过清单 | **NOT VERIFIED** | 无交付证据包 |

## 4. 不应混淆的现有测试

现有合成 fixture 和测试能够证明局部函数或仓储行为，但不能升级为 VLAB Golden：

1. `h3c_mr_syslog_3cd.txt` 是 fixture，没有来源登记、内容摘要、expected manifest 和不可变保存约束。
2. `tests/test_ground_unattended_foundation.py`、`tests/test_ground_unattended_syslog_field_validation.py` 等测试主要直接调用 parser/业务函数，未提供 Product 入口和四库逐条对账。
3. `tests/test_v2_product_syslog_history.py` 具备 Product history 方向的测试资产，但没有本轮 G0/G1 manifest、原始证据 digest 和运行产物。
4. `tests/golden/device_inventory` 是 inventory Golden/synthetic 范围，不能外推为 MR/MESH、Syslog、AC/FIT-AP 或轨旁 AP 的 Golden。

## 5. 最小可执行 VLAB 交付格式

ROG 后续提供的 VLAB 包至少应具备以下结构（仅为验收接口，不在本轮建设）：

```text
vlab/<run-id>/
  manifest.json                 # schema/version/source/device/timezone
  input/<source>/<file>         # immutable input
  input.sha256                  # input digest
  expected/g0.json              #核证 expected and provenance
  expected/g1.json
  product-run.json              # Product entry, build SHA, run IDs
  evidence/raw-receipts.json
  evidence/facts.json
  evidence/current.json
  evidence/history.json
  evidence/reconciliation.json
  logs/run.log
```

关键规则：

- expected 必须有核证来源或明确标记为 `SIMULATED_CONTRACT`，不能把未经核证的历史观察写成 Golden。
- 原始输入和 manifest digest 不可在 replay 中改写。
- 每一条 Facts/Current/History 结果必须能回到 Raw receipt、Task/Session/Generation 和 input digest。
- 失败场景必须记录“Raw 保留、Facts 失败、Current 是否保护、History 是否可追溯”，不能只记录最终 UI 文案。
- 同一输入至少重复两次，核对去重、游标和结果稳定性。

## 6. 需要 ROG 提供的验收证据

1. G0/G1 package 的位置、提交 SHA、manifest SHA-256。
2. 每个期望结果的来源和核证人/核证记录；模拟契约与真实数据分开。
3. Product 启动命令、Backend/Renderer build ID、局点和数据目录。
4. Raw/Facts/Current/History 导出或只读摘要，含 Task/Session/Generation/receipt 关系。
5. 失败、恢复、重复重放和异常退出的结果。
6. Windows 实机执行证据；Linux replay 只能作为补充，不能替代 Windows/Product 验收。

## 7. 结论

**BLOCKED**：本轮无法进行 VLAB Golden replay 审计，因为缺少 G0/G1 Expected 和 Product run evidence。当前可确认的是：仓库有局部 Golden/synthetic 资产和回放代码，但没有足以证明真实业务闭环的 VLAB 证据包。待 ROG 提供实际 package 与运行证据后，CW 可按本报告矩阵逐条复核，不需要重新设计验收标准。
