# NC-CI-BUILD-RELEASE-AUDIT — AR-21 CI 与构建体系审计

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。清单：NC-CI-BUILD-AUDIT.csv（CI-01..12）。

## 一、唯一 workflow 7 jobs 盘点（E1）

`.github/workflows/engineering-hardening.yml`（364 行）+ 两份 3 行 README 桩。jobs：Architecture contract、Python regression without baseline debt、Renderer tests/typecheck/build、Electron tests/typecheck/main build、Main contract smoke、Docs/path/diff guards、Baseline debt audit；blocking gate 聚合任务；pip/pnpm 缓存齐备。结构设计本身专业（无通配基线、新增发现 FAIL），问题全在覆盖与时长：

1. **触发面**：`on.push.branches` 仅 main（+workflow_dispatch）——nc-v2 直推无运行记录（gh 实证，二阶段）。V2 主线证据链断裂（CI-01，TASK-26）。
2. **回归时长**：python-regression timeout 75min（自述优化前近 42min），连推 `cancel-in-progress=true` 使旧运行被取消、failure 与 cancelled 难分（CI-02/03，NC-AUD-062）。
3. **基线豁免**：73 项架构发现 + 2 聚合测试以 `config/ci/baseline_failures.yaml` 按名排除，无到期/owner（CI-05）。
4. **Windows 面**：主力 runner 为 Linux；Windows 原生构建/安装验收不在 workflow（CI-11，TASK-28 前置）。

## 二、构建与发布脚本链（E1）

build/ 23 文件：`build_release.py`/`build_installer.py`/`build_edition_installers.py`（rmtree/copytree 面）、`package_windows.ps1`/`package_local.ps1`（Remove-Item 面）、`prepare_rc_stage.py`（生成 buildEnabled=false 桩）、`clean_build_spec.py`。制品对象为 V1 身份（appId/版本 1.5.29）；`matchesClosedRcPackagedPair` 对 RC 身份的精确匹配与桩拒启动共同构成「无任何可分发 V2 制品」的现状（CI-06/07，与一阶段 NC-AUD-001/060 一致）。

签名面：未见强制代码签名门——与「允许无签名构建、不关闭安全防护」的既定约束一致（CI-08，正面项）。重复完整构建：Renderer/Electron 各有独立 typecheck+build job（必要面），python-regression 与 baseline-audit 的重复度待 TASK-26 分片时一并核（E3）。

## 三、目标门禁（与二阶段 TASK-26 对齐，本阶段补充触发面设计）

- 触发：nc-v2 push/proposal 双面——轻量门（架构契约+定向套件）随每次 push，完整门随 PR/合并；
- 时长：T-L0/L1 快集与 T-L2/L3 慢集分 job（TEST-ARCHITECTURE-DESIGN §四），75min 单 job 解体；
- 豁免：73 项逐项加 owner+到期里程碑，聚合门以 T-L3 正式链断言恢复；
- Windows：windows runner 或自托管专项 job 承接 TASK-28 验收（安装态/长稳），不进每次 push。

## 四、结论

CI 体系「设计严谨、覆盖错位」：唯一 workflow 的对象是 V1 的 main，而 V2 主线在其外。最小修法是触发面+分片+台账三件事（TASK-26），不新建第二套 workflow（避免双门禁漂移）。
