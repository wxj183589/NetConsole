# nc-v2 非生产文件整理记录

> 本文件是基于旧 SHA 的历史整理记录，已被[本轮 V2 文档退役与统一报告](./V2-DOCS-RETIREMENT.md) supersede。它保留当时的文件计数和验证证据，不是当前 docs 清单、V2 规范或发布门。

以 689dbf9 为本轮验证基线。V2 为唯一正式产品，历史导入暂缓。未改生产实现、CI、依赖清单、原始数据或外部分支。

## 目录与处置

| 跟踪范围 | 整理前 | 整理后 | 处置 |
| --- | ---: | ---: | --- |
| docs/ | 1785 | 1788 | archive/ 增加两份旧约定，reports/ 增加本记录 |
| .agents/skills/ | 34 | 34 | 27 个 Skill 均保留，更新 10 个 |
| tests/ | 916 | 916 | 原地扩充 test_project_docs_layout.py |
| scripts/ | 233 | 233 | 更新根、build/、storage/ 说明 |
| apps/desktop_electron/、apps/desktop_renderer/ | 213、1052 | 213、1052 | 仅修改 README，另更新 apps/README.md |

目录层级不变。文件数包括说明、样本和辅助文件。扫描跟踪路径、脚本文件名引用、测试引入、前端清单、历史命名及相同内容候选。静态检索无法证明外部操作员从未使用某个命令。

### 退役与归档

- 移除中英文快速入门的旧启动步骤、Desktop 旧开发操作、以 main 为集成目标的活动指令和 AOCI 强制流程。旧 Full 安装、注册表与索引约定分别存入 [发布记录](../archive/v1-packaging.md) 和 [索引记录](../archive/aoci-governance.md)。路线图双轨讨论、旧版功能矩阵和交付说明原位标为历史。
- 整文件删除清单为空。未证实任何独立 Skill、测试或脚本同时满足仅服务已退役产品、无现存消费者且无诊断或证据价值。未删除旧版原仓、数据、原始日志或历史记录。
- 更新 AGENTS、双语 README、应用入口、架构与 Desktop、开发及变更影响、测试基线、四库与数据根、发布与 Skills 索引。正式启动会使用持久 operator 目录。产品选择见 apps/desktop_electron/src/main/entry.ts，打包选择见 apps/desktop_electron/scripts/package.mjs。旧分派和共享 API 尚存，不能删除或将其视为 V2 默认验收。
- 更新 netconsole 系列的 ap-identity、device-management、rail-base-data、trackside-ap、data-safety、job-center、change-review、project-docs、electron-desktop 和 release-packaging。通用审查、编码、解析和图表等仍有触发场景。新关系使用整数 ID，旧字段仅按现存接口解释。AOCI 仅可辅助定位代码。

### 保留项与引用

- 保留四库、Owner、Scheduler、Tasks、History、Raw 及 Electron、Renderer、Backend 用例。旧身份契约仍有对应模块。test_legacy_mesh_v1_reader.py 验证只读和范围限制，test_v1_* 覆盖盘点、转换、查询与对账，旧 Quick Ping 用例仍验证子进程关闭。新增检查将双语启动说明和三个打包目标同实际 package.json 对照。
- 保留 scripts/storage 的历史盘点、计划、转换、读取、导入和核验工具。保留 maintenance 的旧库证据与隔离演练，dev 的回放与基准。benchmark_v2_collection_engine_a.py 未查到外部文件名引用，但直接测量 FIT-AP 调度和并发。无引用不足以证明退役。
- 保留 build、testing、quality、architecture 和 ui。build_edition_installers.py 仍被 build-edition-installer.mjs 引用，package_windows.ps1 仍有包装入口和测试。旧版流程不作为 V2 交付入口。Renderer 构建测试仍需对比两种配置，防止错误标识。SNMP v1 和 /api/v1 是协议或接口标识。

## 验证范围

- Linux，CPython 3.13，Node 24。两工作区以 pnpm 11.25.0 按锁文件安装并禁用生命周期脚本，未执行要求 11.16.0 的正式打包。
- pytest 定向运行文档与目录、整数底座与 Owner、调度、持久任务与历史、文件 Raw、产品 Tasks/History、身份、历史盘点与转换、Mesh 读取及导入计划。511 通过，3 项 Windows 文件句柄与共享测试跳过，1 项 FastAPI 依赖警告。首次发现的归档相对链接已修复。
- 目录 README 门禁通过。在源码导入路径包含 src 时，历史导入计划模块 --help 正常，未运行真实导入。
- Renderer 的 vite.build-profile.node.mjs 通过 2 项，historyV2 与 v2CollectionHistory 通过 47 项。
- Electron 在工作区执行下列 Bash 命令，56 通过、15 失败、4 跳过。其中 12 项涉及 Windows TEST 路径，2 项涉及 cmd.exe，1 项 persistent-catalog-launch.test.mjs 的 AC 批次状态预期 unconfirmed、实际 undefined，原因待查。单跑产品构建与打包测试 12 通过、2 失败，已包含在上述统计中。保留全部断言。

```bash
node --test scripts/{v2-product-*,integer-runtime-*,persistent-catalog-launch}.test.mjs
```

未完成全量业务回归、Windows GUI、安装升级卸载或现场验收。提交与远端回读值见交付消息。可用 git show --stat 查看本记录所在提交的逐文件清单。
