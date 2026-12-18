# NetConsole V2 资产入库索引

日期：2026-12-18

本索引对应资产分支 `codex-A/netconsole-v2-assets-20261218`，基于已验证的 V2-C 提交 `6ce6b09b2330d43087ef57f62ac03f26a7661614`。本次不修改 V2 原始源码，不合并 `main`，不执行产品发布、生产数据访问或现场验证。

## 已核验交付

| 阶段 | ZIP SHA-256 | 清单 | Bundle |
| --- | --- | ---: | --- |
| V2-A | `809819B5AB7CEFDA52464F7043DABE8A8F1546E0F03F981C704195144F4DC534` | 44/44 | 未提供源码 Bundle；仅有 8.6 引用 |
| V2-B | `1C455BA8F57B6BD318FAA11847B2054ECEBD61CA571C7B6200C9A04EAB5539DD` | 22/22 | `c2f3e0232b800285b0a0b67f759ddb5539fe5991`，完整历史 |
| V2-C | `D0DA5F592D28DB0719AA942E44E6F31AC7439883525F707CB426CCBD2F2D2AAE` | 14/14 | `6ce6b09b2330d43087ef57f62ac03f26a7661614`，完整历史 |

B/C Bundle 已独立克隆；C 包含 B 的 `c2f3e023`，两者均从 `997037d2` 可追溯。`b8ae8de9` 仅作为 A/B 资料引用登记，未在 B/C Bundle 中独立验证。

## 审计边界

- B→C 的既有路径重叠为 5 个：V2 identity contract、V2 shadow、V2 raw response store、vehicle MR online 及其测试。
- V2-A 是架构/源码审阅，V2-B 是云端隔离数据底座审阅，V2-C 是云端隔离产品候选。
- 10 号线独立可信摘要、Windows/Electron、Chromium、现场设备、正式数据库和长期运行仍需单独验收。
- 完整逐项证据、文件清单和本地复核目录见 `D:\study\NetConsole-Workspace\reports\v2-asset-audit-20261218.md` 及同任务 `temp` 目录；不得把缺失的 A Bundle 或未完成的现场证据补造成已完成。

