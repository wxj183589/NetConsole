# Phase 5.7.1 分支整合审计

审计基线 `main@7d423a73` 与 GitHub 一致。产品远端名为 `github`，当前仓库无 `origin`。DevStatus 有独立远端配置。

| 分支 | 开工 SHA | 相对开工 main 独有提交数 | 依赖与 GitHub 同名分支 |
| --- | --- | ---: | --- |
| legacy-architecture-governance | `28d6e201` | 52 | 是 functional-completion 祖先，GitHub 同 SHA |
| legacy-functional-completion | `67865662` | 83 | 是 legacy-ui-ux 祖先，GitHub 同 SHA |
| legacy-ui-ux | `8e80a693` | 163 | 含前三阶段产品演进，GitHub 同 SHA |
| phase55-export | `8e7f0759` | 153 | 对 UI 分支仅一条等效补丁，GitHub 无同名引用 |
| phase55-ground | `a0c10a0e` | 154 | 对 UI 分支仅一条等效补丁，GitHub 无同名引用 |
| phase55-recovery | `1545b1f6` | 157 | 补丁等效于 `3bbe722f`，后续只读连接修订产生测试冲突。GitHub 无同名引用 |
| phase55-terminal-regressions | `74c57bf5` | 159 | 补丁等效于 `2fa73e2a`，GitHub 无同名引用 |

七条源分支与开工主线的 merge-base 都为 `7d423a73`。先合并 UI 分支即纳入治理与功能分支，再按 export、ground、recovery、terminal 顺序保留四个原始分支的提交血缘。Recovery 合并应保留 `c0e4dde5` 引入的只读连接和完整强退、回放去重断言。三个 Phase 5.5 worktree 有既有忽略文件，回收需核验归属和占用。

主线 Full Gate、远端 SHA 和源分支回收以实际执行记录为准。
