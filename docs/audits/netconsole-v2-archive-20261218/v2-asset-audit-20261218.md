# NetConsole V2 资产入库与跨分支审计索引

日期：2026-12-18  
范围：V2-A、V2-B、V2-C 交付包的只读完整性、Git Bundle、提交关系和变更范围核验。

## 交付包

| 阶段 | 来源 | ZIP SHA-256 | 包内清单 | 结论 |
| --- | --- | --- | ---: | --- |
| V2-A | `D:\下载\NetConsole-V2-A-审计交付.zip` | `809819B5AB7CEFDA52464F7043DABE8A8F1546E0F03F981C704195144F4DC534` | 44/44 | PASS |
| V2-B | `D:\下载\NetConsole-V2-B-统一审阅包.zip` | `1C455BA8F57B6BD318FAA11847B2054ECEBD61CA571C7B6200C9A04EAB5539DD` | 22/22 | PASS |
| V2-C | `D:\下载\NetConsole-V2-C-6ce6b09b-云端审阅交付.zip` | `D0DA5F592D28DB0719AA942E44E6F31AC7439883525F707CB426CCBD2F2D2AAE` | 14/14 | PASS |

审计解压目录：`D:\study\NetConsole-Workspace\temp\v2-asset-audit-20261218-01`。三个 ZIP 均成功列举并解压；包内清单逐项重新计算 SHA-256，无缺失、未解析或摘要不匹配项。

## Git Bundle

| 阶段 | Bundle | `git bundle verify` | HEAD/ref | 独立克隆 |
| --- | --- | --- | --- | --- |
| V2-A | 无源码 Bundle；仅有 `8.6-bundle-ref.txt` | NOT VERIFIED | `b8ae8de960804b4803470a5e04c9ada31eda036c`（资料引用） | NOT RUN |
| V2-B | `NetConsole-V2-B.bundle` | PASS，完整历史 | `c2f3e0232b800285b0a0b67f759ddb5539fe5991` / `dot/nc-v2-b` | PASS，2915 commits |
| V2-C | `NetConsole-V2-C-source.bundle` | PASS，完整历史 | `6ce6b09b2330d43087ef57f62ac03f26a7661614` / `dot/nc-v2-c` | PASS，2976 commits |

B/C Bundle 均在隔离目录成功克隆。C 的 HEAD 包含 B 的 `c2f3e023`，B/C 均从 `997037d270301037cef49354e115b9f97dfe5dd4` 可追溯。`b8ae8de9` 不在 B/C 独立源码 Bundle 的可验证对象中，当前本地仓库也没有该对象；因此仅登记为交付资料引用，不宣称已独立验证。

## 跨分支变更范围

以 V2 原始产品基线 `997037d2` 为基准：

- V2-B：65 个文件，`10583 insertions / 73 deletions`。
- V2-C：170 个文件，`24815 insertions / 292 deletions`。
- V2-C 相对 V2-B：110 个文件，`14246 insertions / 233 deletions`。
- B→C 的路径重叠为 5 个：`v2_identity_contract.py`、`v2_shadow.py`、`v2_raw_response_store.py`、`vehicle_mr_online.py`、`tests/test_v2_shadow.py`。

变更范围按 `src`、`tests`、`docs`、`apps`、`scripts`、`config` 分类核对；未执行产品代码合并、cherry-pick、rebase 或重写历史。

## 交付边界与未决项

- V2-A 报告定位为源码/架构审阅，不是 Windows、现场、正式数据库、发布或迁库验收。
- V2-B 报告明确 10 号线独立可信 SHA 和验收仍缺失，不能签署全量无保留通过。
- V2-C 是云端隔离产品候选，不是生产切换、现场验收或 Windows/Electron 安装态验收；Chromium 用例未验证，Windows 专用 fping 测试未纳入 Linux 计数。
- 未访问生产数据库、未连接现场设备、未构建安装包、未启动 V2-D、未处理 Next/Bridge/AOCI。
- A 阶段源码 Bundle 缺失；不得根据审计文档伪造或补造 Bundle。

## 分支入库

基于已验证的 V2-C HEAD 创建独立资产分支并推送 GitHub：

`codex-A/netconsole-v2-assets-20261218` → `46ac4b57`（父提交 `6ce6b09b2330d43087ef57f62ac03f26a7661614`）

该分支仅新增 `docs/audits/netconsole-v2-asset-intake-20261218.md` 审计索引，不包含产品代码修改；现有 `main` 工作树的 `_runs/`、`diagnostic/`、`test-data/` 未触碰。

