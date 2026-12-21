# NC-DEV-SCRIPTS-TOOLS-AUDIT — AR-21 研发脚本与工具审计（含资源成本）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。清单：NC-DEV-SCRIPT-INVENTORY.csv（SCR-01..14）。方法：静态阅读与模式扫描（E1）；未执行任何脚本。

## 一、脚本区结构与用途分层

scripts/ 221 文件 70,663 行：maintenance 85/39,318（一次性数据维护沉积）、dev 56/13,053、build 23/8,188、storage 14/3,366、architecture 18/2,293、quality 11/2,117、testing 3/302、ui 7/371、root 4/1,655。引用面：209 基名中 124 个被文档/CI/Skills 文本引用（E1），85 个零引用候选（SCR-12，动态调用不可见、不得直接定性）。tools/ 仅 6 文件 2,166 行（近月低更新），独立保留无虞。

## 二、数据安全模式扫描（静态，重点）

| 模式 | 文件数 | 代表与风险 |
|---|---|---|
| rmtree | 16 | 多在 build/（构建清理，风险中）与个别 dev/实验（风险中高，SCR-11） |
| Remove-Item | 3 | package_*.ps1、tray e2e（范围须人工确认） |
| DROP TABLE | 2 | maintenance schema 构建（KEEP-V1，隔离） |
| DELETE FROM | 5 | maintenance 数据修复类（KEEP-V1） |
| 硬编码盘符路径 | 9 | maintenance 回填/诊断类 |
| copytree/move | 3 | 数据根迁移（KEEP-V1） |
| format/diskpart | 0 | 未检出（正面） |

结论分级：**高风险面集中在 scripts/maintenance 的 V1 数据脚本**——处置为 KEEP-V1（留 V1 维护体系、不得在 V2 默认流程出现），而非删除（main 仍需维护能力）。构建区 rmtree 随 TASK-11 制品线重写时收敛范围确认。未发现「启动时重复初始化正式库」「清空 V2 根」类逻辑（静态范围内）。

## 三、重复与可合并面

- 构建脚本族（build_release/build_installer/package_*.ps1/prepare_rc_stage）：目标 V2 单一制品线后收敛为「构建入口+RC 桩」两件（SCR-01/02/03）。
- 零引用候选 85 面：须七面核查（静态导入/动态导入/字符串引用/配置驱动/文档引用/CI 引用/手工频次）后方可定性（RET-04），本阶段只登记。
- 质量门脚本（baseline_aware_pytest/check_*）：保留并加台账（SCR-08）。

## 四、研发资源与磁盘成本（本节即 AR-21 资源成本审计）

- 仓内可见成本：受管体积（docs 26.11MB + resources 11.04MB + tests 10.34MB…）**不等同**云电脑磁盘占用（node_modules/venv/构建产物均未跟踪，本审计不计量）；
- 可测浪费点（仓内证据）：双份 AOCI 生成物 2.45MB（含每次认知更新的 diff 噪声）；docs/reports 截图群随历史报告持续膨胀（证据性质正当，靠索引按需而非删除治理）；267 README 桩的生成维护成本（门禁驱动，DOC-10）。
- 治理原则（沿用任务书）：成果及时提交推送、完成任务的临时工作树安全释放、清理前确认可恢复、不删在用依赖与活动工作树。云端临时环境的实际占用属 ROG/云侧 E4，不作结论。

## 五、结论

脚本面最大风险是 maintenance 区的 V1 数据脚本与默认流程的距离（保持 V1 隔离即可控），最大冗余是零引用候选面（待核）与构建族双线（待 TASK-11 收敛）。不预设脚本精简比例；逐个定性后按 RET-04/07 分流。
