# Phase 5.8.4 Full Gate

产品基线为 `480fa720163ceda5215ba3e28c195a4053150ac1`。从安装了开发依赖的产品仓库，检出并固定候选 SHA 后执行：

~~~powershell
.venv\Scripts\python.exe -u -m scripts.quality.local_gate --mode full --base-sha 480fa720163ceda5215ba3e28c195a4053150ac1 --head-sha <候选提交>
~~~

Full Gate 检查仓库布局、Workspace Layout、Python、Renderer、Electron 合同、架构、Main Contract、Ruff、文档路径和 Git 差异。源码 Electron 的人工可观察行为证据与开发构建单列。此阶段不执行安装包、Portable 和发布流程。

实际候选 SHA、逐项状态和日志位置记录在同阶段 DevStatus 验收文件 `PHASE584_FINAL_ACCEPTANCE.md`。该文件位于独立仓库，Gate 被检验的产品提交可保持固定。
