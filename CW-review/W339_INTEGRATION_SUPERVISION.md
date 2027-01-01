# W339｜未集成成果监督审计

## 1. 审计结论

- 审计时间：2027-01-01
- 审计范围：A193/A194、A197、A202/A203、D198，以及当前可见的相关 PR/远端分支
- 当前正式基线：`github/nc-v2@d6042340c5e1164765ee2ff3b2db423ce50831e4`
- 结论：`PARTIAL`
- FIT-AP 独立分表进入正式主线：`NO-GO`
- 说明：本报告监督提交、分支、PR、补丁等价关系和最小集成顺序，不代替 DSH 生产集成，也不把 PUSHED、MERGEABLE 或测试自报提升为 INTEGRATED/VERIFIED。

本轮确认存在一条仍未进入 `nc-v2` 的 FIT-AP 候选栈。A202 不是 A194 原提交已经合入，而是基于较新的主线重新移植 A194 基础；因此应按当前基线选择性集成 A202/A203/D198，不能继续对旧 SHA 直接 cherry-pick，也不能把旧 A193/A194 的提交状态写成已集成。

## 2. 最新 GitHub 回读

| 项目 | GitHub 实际状态 | 与当前 `nc-v2` 的关系 | 监督判断 |
|---|---|---|---|
| A193 `codex-A/A193-fit-ap-static-base` | `32a14df1506aa84a887246e31cadccdcb0fdf4c4` | `git cherry` 为 8 个 `+`；旧共同基线 `09ed2b29...`，相对当前主线 `behind/ahead=52/8` | 原提交未集成；内容被 A202 的移植提交部分复用 |
| A194 `codex-A/A194-fit-ap-device-boundary` | `a9014cdfd341962e5c75638e6e6d6d9553a14248` | `git cherry` 为 9 个 `+`；相对当前主线 `behind/ahead=52/9` | 原提交未集成；不应直接作为当前集成输入 |
| PR #163 | OPEN、DRAFT；base=`nc-v2`；head=`codex-A/A194-fit-ap-device-boundary`；mergeable=`true` | PR head 仍为旧基线栈 | `OPEN/DRAFT` 不是主线集成证据 |
| A197 `codex-A/A197-deep-mr-evidence-consume` | `0eeccc25e502ea04e0b5560256b45426d7b3361d` | `git cherry` 为 1 个 `+`；独立 Deep MR 变更 | 与本轮 FIT-AP 栈无直接等价关系，保留独立处理 |
| A202 `codex-A/A202-fit-ap-scoped-catalog` | `0ee9edff810255b04c1039c45f4482f5eea597dc` | `git cherry` 为 2 个 `+`；当前基础为 `ffc9337a...`，`behind/ahead=5/2` | 当前最小 FIT-AP 集成候选；仍是未集成候选 |
| A203 `codex-A/A203-split-ordinary-read` | `f448e5a3430dc89ae1bc9990b773f7bb95590212` | `git cherry` 为 2 个 `+`；当前基础为 `743ee840...`，`behind/ahead=2/2` | 依赖 FIT-AP typed catalog/ordinary read 组合；未集成 |
| D198 `codex-D/D198-fit-ap-catalog-consumer` | `d677718293237cc68d35cf1113d392e96eda9d58` | `git cherry` 为 2 个 `+`；当前基础为 `ffc9337...`，`behind/ahead=5/2` | Renderer 预激活消费者；未集成，且仍需真实页面接线 |
| C201 `codex-C/C201-ac-resource-observed-recovery` | 与 `d6042340...` 相同 | 无独有提交差异 | 不列入未集成候选 |

当前 `github/nc-v2` 搜索 `fit_ap_devices`、`fit_ap_radios`、`fit_ap_wlans`、`FIT_AP_SPLIT`、`split_fit_ap` 均无结果；这与 W336 的主线缺口结论一致。

## 3. 补丁等价性和真实边界

### A193/A194 与 A202

A202 的首个提交 `a0949c9df2b74d536748e5ad9aa1c414ef326ca8` 明确注明来源为 A194 `a9014cdf...`，并把 A194 的 9 文件基础变更移植到当前基线。该事实只能说明“存在当前基线上的补丁复制/移植”，不能说明 A194 原提交已经进入 `nc-v2`。

A202 的第二个提交 `0ee9edff810255b04c1039c45f4482f5eea597dc` 新增 FIT-AP typed static catalog 的后端和 Repository，以及定向 API 测试；它仍未形成 Radio/WLAN、Dynamic、Tasks、History、Raw/Facts 的完整业务闭环。

### A203 与 D198

A203 在当前线增加普通设备读隔离，包含 A202 相关基础；应先检查并选择性合入 A202 的当前基线补丁，再评估 A203 的消费者和回归，不应将 A203 作为脱离基础的独立 FIT-AP 完成项。

D198 增加 Renderer API、组件和组件测试，但本轮回读显示其引用只存在于新增组件及测试中，未证明已经接入实际 AC 管理页面、导航或正式业务入口。因此它是“预激活消费者”，不是 Renderer 已接管证据。

## 4. 最小集成建议

按当前 `nc-v2@d6042340...` 重新核对并串行选择性集成：

1. 先评估 A202 的 `a0949c9...` 当前基线 FIT-AP 分表基础，避免直接 cherry-pick 旧 A193/A194 栈。
2. 再评估 A202 的 `0ee9ed...` typed static catalog 后端/API，补齐所有真实调用者和错误类型边界。
3. 在基础消费者回归后再评估 A203 的普通设备读隔离，确认不会保留 `devices.kind='fit_ap'` 或 `fit_ap_ac` 的旧生产读路径。
4. 只有在实际 AC 管理入口、路由/导航、API 和 Renderer 组件闭环后，再评估 D198；不能仅因组件和测试存在而宣称 UI 接入。
5. 对 Radio/WLAN、Dynamic、Tasks、History、Raw/Facts 及光衰历史引用继续执行 W336/W337 审计；当前 FIT-AP static catalog 候选不能作为四库完整接管。
6. A197 保持独立审查和集成决策，不与 FIT-AP 补丁合并成一个“已覆盖”状态。

## 5. 验证矩阵

| 检查项 | 状态 | 证据/边界 |
|---|---|---|
| 重新获取 GitHub 最新 `nc-v2` | `PASS` | `github/nc-v2@d6042340...` |
| 相关远端分支和 PR 回读 | `PASS` | A193/A194/A197/A202/A203/D198、PR #163 |
| 提交是否已成为 `nc-v2` 祖先 | `FAIL` | 相关候选 `git cherry` 仍为 `+`；A202 是新提交的移植栈 |
| 主线 FIT-AP 分表符号 | `FAIL` | 当前 `src/apps/tests` 无 split symbols |
| PR mergeable 状态 | `PASS` | PR #163 API 返回 `mergeable=true`，但仍为 OPEN/DRAFT |
| 语义集成准备度 | `FAIL` | 旧消费者、入口接线、四库链路和真实回归未闭合 |
| 产品持久化、Electron/Windows、真实 AC/现场 | `NOT VERIFIED` | 本轮未将候选提升为产品或现场验收 |

## 6. 风险与监督整改项

- `PUSHED`：A193/A194/A197/A202/A203/D198 均只能证明远端分支可见，不能证明已进入 `nc-v2`。
- `INTEGRATED`：即使选择性合入 A202/A203/D198，也必须回读主线 SHA 和文件 blob，并执行消费者回归后才能使用该状态。
- `VERIFIED`：仍需独立区分合成测试、隔离数据库、Product 持久化、Windows/Electron、真实设备和现场验收。
- DSH 应建立“原始候选 SHA → 当前基线移植提交 → 正式主线 SHA → 消费者回归 → Windows/现场证据”的映射，避免旧 PR 长期代表新补丁。

本报告只新增 CW 审计文档，不修改生产代码、数据库、正式主线、DSH 工作区或 ROG 工作区。
