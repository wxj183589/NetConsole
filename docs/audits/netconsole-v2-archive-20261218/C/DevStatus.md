# NetConsole V2-C DevStatus

- 源码提交：6ce6b09b2330d43087ef57f62ac03f26a7661614
- 分支：dot/nc-v2-c。产品基线 997037d2；8.6 冻结点 b8ae8de9；V2-B 起点 c2f3e023。未推送、未合并 main，未正式打包或发布。
- 状态：云端隔离产品候选，旧实现仍可运行。不是生产切换验收。未连接现场设备、本地电脑或正式数据库；本包不包含现场原件、测试数据库、导出样本或 Windows 安装包。
- 原生子智能体优先以 GPT-6.2 Astra / High 执行源接入、并行验证、性能、任务中心和前端等工作。本阶段未观察到子智能体降级，不声称总控运行档位或持续后台执行的独立证据。

恢复源码：在空目录运行以下命令；不需要先有 V2-B 仓库。

    git clone --branch dot/nc-v2-c NetConsole-V2-C-source.bundle NetConsole-V2-C
    git -C NetConsole-V2-C bundle verify ../NetConsole-V2-C-source.bundle
    git -C NetConsole-V2-C rev-parse HEAD

以上假定在解压后的交付目录中运行，Git 会创建新的源码目录，不改用户现有项目。

本提交全量定向回归：553 项 Python 通过，真实 Chromium 跳过 1 项，另排除 2 项已在 V2-B 原样复现的 Linux 上 Windows fping 工具发现测试。Vue 及路由 27 项通过，类型检查、Vite 开发构建、Ruff 和架构门禁（12/12，零豁免）通过。

下一步：在用户认可的隔离环境中验证 Chromium / Windows Electron、各源协作的长期资源边界、生产默认切换和已发布旧功能的完整兼容回退。不以云端模拟覆盖现场；10 号线独立摘要仍登记 V2-F，不开始 V2-D。
