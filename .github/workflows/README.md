# Engineering hardening workflow

`engineering-hardening.yml` 是 PR、`main` / `nc-v2` push 和手动触发的基线感知回归门禁。固定使用 Windows、Python 3.13、Node 24、pnpm 11.19.0、仓库 requirements/constraints 和两个 pnpm lockfile。正式 `main` 的 push、面向 `main` 的 PR 和 `main` 手动运行，执行完整 V2 架构检查及不使用基线排除的核心采集、整数身份、四库和历史导出定向回归；`nc-v2` 仅作为迁移观察分支保留基础门禁。既有 Renderer、Electron、构建及阻断门禁继续执行；这些自动化检查不替代 Windows 安装态和现场业务验收。
