# NetConsole 1.5.23 组织结构与 AP 布点设计定向验收

**PARTIAL** · 2026-12-07 · 当前分支 `codex-A/ap-engineering-interval-association-20261206`

双分辨率源码 Electron 界面、Renderer 定向测试、后端定向测试、TypeScript 检查和 Renderer Build 均通过。Excel 导出 Worker 生成了可读取的工作簿，Windows 原生另存为未确认落盘到指定验收路径。验收使用对话中的八项截图标注文案与隔离合成数据。

## 本轮变更

| 范围 | 结果 | 主要文件 |
| --- | --- | --- |
| 组织结构 | 移除方向规则横幅及缺失提示横幅，移除综合视图中的工程名称、正式站名及来源说明行。交换机映射收进站点页头，工程名称和正式站名仍可在原节点编辑入口维护。站间区间默认折叠，手动展开后切站和刷新保留展开状态。 | `InfrastructureStationWorkbench.vue`、`InfrastructureWorkbench.vue` |
| AP 详情 | 工作区内 400 px 浮窗根据选中 AP 调整位置，最大高度 80%，正文独立滚动，支持关闭按钮和 Escape。保留基本信息、工程归属、变更历史、设计关联及工程区域编辑。 | `InfrastructureStationWorkbench.vue` |
| 关联历史 | 建立、更换、解除及关闭记录展示业务名称和结果。点位、方向、区间与公里标优先读取历史快照。缺快照时仅用相同稳定点位和版本匹配名称。旧历史无 AP 名称快照时使用当前站点 AP 档案并明确标注时点。找不到对象时给出归档或当前不可见的提示。 | `RailApDesignAssociation.vue` |
| 建设项目 | 工程关系、组织设备编辑和设备档案维护使用已有项目名称。名称缺失或只有内部占位 ID 时显示「未命名建设项目」，选项和保存仍传原项目 ID。 | `RelationshipEditor.vue`、`OrganizationAssetsDialog.vue`、`DeviceArchiveMaintenanceDialog.vue`、`infrastructurePresentation.ts` |
| 布点工具栏和系统设置 | 移除打印、PDF 和数据库升级与备份区域。Excel、版本对比、草稿、关联及发布流程使用既有入口。保留既有 PDF 任务与制品识别、数据库备份与升级服务及迁移 API。 | `RailApDesignView.vue`、`SystemSettingsView.vue`、`exportEntryAudit.test.ts` |

## 验证结果

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| Renderer 定向 Vitest | PASS · 10 个测试文件，85 项 | 浮窗、历史名称、切换区间树、建设项目内部值与保存、布点工具栏、系统设置和导出入口审计。 |
| Python 定向 pytest | PASS · 20 项 | AP 方向不匹配拦截、关联发布与审计、数据库升级和备份 API、Excel 工作簿。 |
| TypeScript 和 Renderer Build | PASS | `pnpm exec vue-tsc -b` 和 `pnpm build`。构建仍提示控制台高亮选择器和部分资源体积。 |
| Workspace 目录检查 | PASS | `python -m scripts.check_workspace_layout`。生产修改和删除数据库计数为零。 |
| Electron 1920×1080 与 2560×1440 | PASS · 各 7 步 | Windows 源码 Electron，验证实际内容视口和 PNG 尺寸。组织树、综合、区间、设备、详情浮窗、设计关联历史、建设项目、布点工具栏和系统设置使用隔离测试局点和合成查询响应。 |
| Electron Excel | PARTIAL | 工具栏入口、Renderer 保存协调器、真实导出任务 `COMPLETED` 及工作簿生成已验证。测试制品 22,056 字节，含 21 个可读取的工作表，文件哈希与任务记录相符。原生对话框自动化未确认目标文件名，指定验收路径的另存结果未验证。 |

双分辨率截图、步骤清单和 Excel Worker 样本位于 Workspace 的 `reports/tests/ui-1.5.23-01a25055`。每种尺寸包含 `overview`、`interval`、`detail`、`history`、`project`、`design`、`settings` 共 7 张 PNG，索引为 `results.json`。

仅执行本次涉及的定向测试，无全量测试、全仓库架构检查或全量打包。生产和长期真实开发数据无写入。API 契约、Schema、稳定 ID、方向计算、工程关系和审计快照继续按原实现工作。
