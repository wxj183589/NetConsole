# NetConsole 剩余任务状态

更新时间：2026-12-10
基线：`github/main` / `679c6094717cba6482c4871dcf8d54bce30134b1`
当前分支：`codex-A/p0-ci-stability-20261210`

## 本轮完成的 P0 门禁修复

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| Main contract smoke | PASS | `run_main_contract_smoke.py --run-id local-p0-main-contract-20261210-rerun`：12 passed |
| Architecture boundary | PASS | `check_architecture_boundaries.py`：0 finding |
| Baseline debt audit | PASS | 73 条既有 architecture 债务精确匹配；新增 0；ruff 新增 0 |
| Docs/path guard | PASS | 定向质量测试：22 passed |
| Python 质量回归 | NOT RUN | 本轮未运行全量 Python 回归；已运行主契约及受影响模块定向测试 |
| Renderer 定向回归 | PASS | 2 个受影响文件：57 passed |
| Renderer 全量回归 | BLOCKED / NOT VERIFIED | canonical Vitest 全量运行依赖本机 `localhost:3000` 服务，出现 `ECONNREFUSED` / `ECONNRESET`；未将其报告为 PASS |
| Renderer typecheck | PASS | `pnpm exec vue-tsc -b` |
| Renderer build | PASS | `pnpm exec vite build`；仅有既有 CSS/大 chunk 警告 |

本轮还将历史验收审计文件归档到项目内既有归档目录，修复文档中的失效仓库截图引用，并将架构债务固化为精确基线清单。基线清单只记录既有债务，不放宽新问题门禁。

## 后续任务矩阵

| 优先级 | 任务 | 状态 | 下一步 |
| --- | --- | --- | --- |
| P0 | CI 主契约、架构、文档和 Renderer 稳定性 | PARTIAL | 推送本分支并等待 CI；补齐可提供 `localhost:3000` 的完整 Renderer 环境后复跑 |
| P1 | Task DB 审计与性能 | PENDING | 先按 Canonical 文档做只读审计，再进行隔离数据验证 |
| P1 | Comware V5/V9、Installer/DataRoot | PENDING | 分别定位现有实现和 CI 证据，保持真实数据边界 |
| P2 | AP 设计、Excel/WPS | PENDING | 仅在现有仓库边界内推进；不扩展到云端 WPS/API |
| HZL10 | FIT-AP 自动发现、物理归属和组织更新 | PENDING | 从 `github/main` 建立独立分支，先完成代码/Schema/历史关系只读审计 |

## 数据与验收边界

本轮只修改源码、测试、CI 基线和项目文档；未写入 `D:\NetConsoleData-dev` 或 `D:\NetConsoleData`。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
```

未完成项不得作为产品验收通过。HZL10 任务必须继续遵守仅限 `D:\NetConsoleData-dev\sites\hzl10`、精确身份匹配、冲突待核验、保留人工归属和不删除最后关系等约束。
