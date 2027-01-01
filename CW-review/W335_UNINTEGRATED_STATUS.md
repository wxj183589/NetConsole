# W335｜未集成成果状态变化

## 核对方法

以当前远端 `origin/nc-v2=d6042340c5e1164765ee2ff3b2db423ce50831e4` 为目标，核对远端分支 tip 的祖先关系，并使用 `git cherry origin/nc-v2 <tip>` 区分原始 SHA、patch-equivalent 和尚未进入主线的提交。

状态含义：

- **INTEGRATED**：原始 tip 是当前主线祖先，或本轮明确显示其全部内容已进入主线。
- **PATCH-EQUIVALENT / NOT ORIGINAL SHA**：原始 tip 不是祖先，但 `git cherry` 只显示 `-`，表示内容已有等价补丁；仍需复测确认。
- **PUSHED / NOT INTEGRATED**：远端分支存在，但提交内容尚未进入当前主线。
- **OPEN/DRAFT**：GitHub PR 仍为草稿，不能当作集成。

## 重点成果

| 工作 | 远端 tip | 当前状态 | 证据 |
|---|---|---|---|
| A187 | `f11707f2832412bf2d483333f40ddc6e1230e976` | **PATCH-EQUIVALENT / NOT ORIGINAL SHA** | `git cherry` 为 `1 -`；原 tip 非祖先。 |
| A188 | `bbc7a2c52a02ad82f601caad2d8f61f2f7966803` | **PATCH-EQUIVALENT / NOT ORIGINAL SHA** | `git cherry` 为 `1 -`；原 tip 非祖先。 |
| A189 | `9b04da4fc7387f9f779e31264c77d497c4af7ca8` | **PATCH-EQUIVALENT / NOT ORIGINAL SHA** | `git cherry` 为 `1 -`；原 tip 非祖先。 |
| B214 | `f720ceecaf765eff3f861914e85b0264c59ff75d` | **PATCH-EQUIVALENT / NOT ORIGINAL SHA** | `git cherry` 为 `1 -`；原 tip 非祖先。 |
| C192 | `3e1eff44b1f52a6219446c597245ca0c84c1715e` | **PATCH-EQUIVALENT / NOT ORIGINAL SHA** | `git cherry` 为 `1 -`；原 tip 非祖先。 |
| C193 | `e22fa7468efa43c06b2576f8afa6a51c0a3d4fa1` | **PATCH-EQUIVALENT / NOT ORIGINAL SHA** | `git cherry` 为 `1 -`；原 tip 非祖先。 |
| D194 | `d886c07a63b40c1e05f5e894b156f50684dc7cd1` | **PARTIAL** | `git cherry` 为 `2 +, 1 -`；部分内容仍未进入。 |
| E211 | `5e607bab1ce0ac363b1fbea2f0d31bf57372bd49` | **PUSHED / NOT INTEGRATED** | `git cherry` 为 `2 +`。 |
| F200 | `dbeea5b75285b12b3a34fc032a9ae000d64dfe07` | **PUSHED / PARTIAL** | `git cherry` 为 `5 +`；主线已有部分相关 H3C/旧 Facts 修复，但不能扩大为完整 F200。 |

## A19x/A20x 与 D198

| 工作 | 远端 tip | 当前状态 |
|---|---|---|
| A192 | `09c74891a9a2bd1a3836397521524c5d9f5600c3` | **PUSHED / NOT INTEGRATED**，10 个 `+` |
| A193 | `32a14df1506aa84a887246e31cadccdcb0fdf4c4` | **PUSHED / NOT INTEGRATED**，8 个 `+` |
| A194 / PR #163 | `a9014cdfd341962e5c75638e6e6d6d9553a14248` | **OPEN/DRAFT / NOT INTEGRATED**，9 个 `+`；GitHub 状态 `MERGEABLE/CLEAN` 只表示可合并性，不表示语义验收。 |
| A195 | `f141e3ef5cfc5699c32ea2ea8b9153310e64a7f1` | **INTEGRATED**，tip 为当前主线祖先 |
| A196 | `35c74a60762ce8ffbb330cc96ea0d4f0eeb3842e` | **INTEGRATED**，tip 为当前主线祖先 |
| A197 | `0eeccc25e502ea04e0b5560256b45426d7b3361d` | **PUSHED / NOT INTEGRATED**，1 个 `+` |
| A198 | `d389e3722cc4382ae72c2f403000dae33919779e` | **INTEGRATED**，tip 为当前主线祖先 |
| A199 | `996519bf2f5b893e3bda782ed4b950871a931d9f` | **INTEGRATED**，tip 为当前主线祖先 |
| A200 | `7f1aa977c2702ae61e38f6fdc6140b29e76542cf` | **INTEGRATED**，tip 为当前主线祖先 |
| A201 | `546bd52ce0020cd016e77ed085c836c203c2ce29` | **INTEGRATED**，tip 为当前主线祖先 |
| A202 | `0ee9edff810255b04c1039c45f4482f5eea597dc` | **PUSHED / NOT INTEGRATED**，2 个 `+` |
| A203 | `f448e5a3430dc89ae1bc9990b773f7bb95590212` | **PUSHED / NOT INTEGRATED**，2 个 `+` |
| D198 | `d677718293237cc68d35cf1113d392e96eda9d58` | **PUSHED / NOT INTEGRATED**，2 个 `+` |

## PR 状态

- PR #163：OPEN、DRAFT、base `nc-v2`、head `codex-A/A194-fit-ap-device-boundary`、head `a9014cdfd341962e5c75638e6e6d6d9553a14248`、9 commits、9 files；仍不能直接合入。
- D198 当前仅核实到远端分支 `codex-D/D198-fit-ap-catalog-consumer`，没有独立 Product backend split API；其 Renderer 代码依赖 A202/A203 类型 API。
- A203 的分支内容包含后端/Repository split 候选和测试，但未进入主线。

## 可直接进入下一步的成果

1. A195/A196/A198–A201：内容已在主线，可由 ROG 继续做 Product/Windows 复测，不需要重复 cherry-pick 原始 tip。
2. A193/A194/PR #163：可以作为 split foundation 候选，但必须以当前 `d6042340c` rebase 后做语义审查和普通 CRUD 负向覆盖。
3. A203：应等待 split foundation 进入主线后再接入；不建议单独合入其 Renderer/API 消费者。
4. D198：应等待 typed backend API 和主线 split model 后再接入，避免 pre-activation UI 依赖旧 mixed model。
5. E211/F200：保留原始分支和测试，逐 commit 选择性整合；当前不能按完整任务 VERIFIED。
