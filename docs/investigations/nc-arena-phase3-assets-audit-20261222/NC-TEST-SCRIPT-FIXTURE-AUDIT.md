# NC-TEST-SCRIPT-FIXTURE-AUDIT — AR-18 测试运行器与夹具审计

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。清单见 NC-TEST-SCRIPT-AUDIT.csv（TSA-01..10）与 NC-TEST-FIXTURE-AUDIT.csv（TFX-01..08）。方法：静态配置与脚本阅读；未执行用途不明脚本。

## 一、运行器盘点（无多套 pytest）

- **pytest 主面**：`tests/conftest.py` 单文件配置 + `scripts/quality/baseline_aware_pytest.py` 基线感知包装（73 项按名排除执行面）。优点：单入口、无通配排除。问题：基线无到期（TSA-01，TASK-26 台账化）。
- **CI 面**：唯一 workflow 7 jobs（Architecture contract / Python regression / Renderer / Electron / Main smoke / Docs guards / Baseline debt audit），pip+pnpm 缓存齐备；结构问题在触发面（仅 main）与取消策略（CI-01..03），不在运行器本身。
- **Electron 面**：mjs 契约测试群（TSA-08）+ Go 原生测试一例（elevated-launcher），与 pytest 面分工明确（进程身份/契约），无重复建设迹象。
- **Renderer 面**：295 spec + 视觉夹具页（TSA-09/TFX-03），混杂分账问题见下。
- **手工 E2E**：`scripts/dev/tray_site_sync_e2e.ps1` 一例含 Remove-Item——静态标记 INVESTIGATE（TSA-04）：删除范围须人工确认后才可继续手工使用，本审计不执行。

未发现：重复安装依赖机制、吞退出码包装、自动重试掩盖失败的配置（workflow 与脚本静态阅读范围内，E1；运行器运行时行为 E4 待 ROG 验证）。

## 二、并行与资源

- 无界并行面：pytest 默认串行收集（xdist 未见配置）；CI jobs 并行受 GitHub 限制。风险在「无并行」而非「无界并行」——75 分钟上限（NC-AUD-062）即其症状。
- 临时文件/进程遗留：静态不可判定（E4），列入 ROG 验证清单（测试后进程枚举、tmp 目录体积）。

## 三、夹具与测试数据

- **优项**：无跟踪 .sqlite/.zip（TFX-04）——合成数据走生成器/临时库 fixture，仓库体积干净。
- **样本散落**：fping/syslog 合成响应以测试代码内字符串为主（TFX-07，E3），建议集中样本库并标协议版本（TASK-22 连带）。
- **视觉夹具**（TFX-03）：`*Fixture.vue` 五页为开发资产，与回归 spec 同处一目录被误计——建议标注分账（不删）。
- **证据型大文件**（TFX-05/08）：截图与 runtime-evidence.json 属历史证据，体积账面约 1.2MB+截图群；保留并入证据索引，与回归数据分账。
- **敏感信息**：本次盘点未检出凭据类夹具文件（文件名与类型面，E1 范围内）；内容级扫描超出静态审计诚实范围，标记待深度扫描（不复制任何原文）。

## 四、结论

运行器面健康（单 pytest 入口 + 分工明确的 Electron/Renderer 门）；主要问题是 CI 触发/取消/时长三项结构问题（TASK-26）与 tray ps1 一例删除模式（人工确认项）。夹具面优于平均水平，增量动作仅为样本集中与视觉分账。
