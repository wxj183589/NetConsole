# 1.5.23 多局点轻量迁移包第二轮验收

**总状态 PARTIAL**。基线为产品 bfd558e6、DevStatus d145eac 和 Draft PR #136。沿用原分支、局点 ZIP 格式、数据库白名单、SQLite 工程合并和预检确认令牌。继续使用 Electron 原生文件选择器、后端任务、注册表及目录发布日志。

| 范围 | 本轮结果 |
| --- | --- |
| 轨旁 AP | 沿用轨旁 AP 导出器，从迁移数据库的工作副本生成独立 XLSX，保留其 Sheet 和列。记录来源局点、迁移数据版本、工作簿版本、业务内容哈希和文件 SHA-256。恢复后的文件可用 openpyxl 打开。业务光衰处理主表与事件继续纳入，原始采集历史仍排除 |
| 工程附件 | 从 AP 设计版本数据库识别局点 `files/` 下受支持的 CAD、PDF 和图像引用。保留相对路径及文件字节，预检展示缺失和外部引用。测试覆盖草稿图纸、同包恢复及内容冲突。绝对路径、外部资源及无文件类型的工程引用仍需人工核对 |
| 终端设置 | 迁移字体、字号、配色和编码到局点内的参考配置。测试确认目标机器全局配置未被覆盖，本机日志目录、录制路径、命令历史、会话和认证字段未迁移。参考文件当前没有产品内应用入口 |
| 文件校验 | 核验 SQLite、工作簿、附件以及 Manifest。包内哈希用来检查一致性，发布者身份不在该校验的覆盖范围内 |
| 异常事务 | 写锁超时有明确提示且释放后重试成功。取消及附件写入失败会清理未发布暂存，SQLite 外键断裂或文件改动会阻止预检。复验既有目录替换恢复日志。实际进程强杀、已存在局点新增附件的跨文件事务和完整实机故障矩阵待验 |
| 公共工程数据 | 组织节点、正式区间、项目和局点 SQLite 引用相互耦合。单包继续保留完整恢复能力，跨局点共享数据重建和公共版本冲突处理本轮尚未实现 |

## Electron 验收

源码 Electron 使用合成数据白名单和单独的持久化运行目录。实际调用 Windows Open 对话框、预检 API、后台导入及局点切换，检查组织结构、AP 布点设计和轨旁 AP 业务页面。预检宽度和内容宽度均为 920 像素，抽查页面未出现整页横向滚动。轨旁页面使用空台账夹具，未验证实际 AP 台账或长文件名。

本机 2560×1440 显示模式有效。Windows 拒绝应用 1920×1080 显示模式，错误码为 -5。第二组证据来自外尺寸为 1920×1080 的真实 Electron 窗口。双物理分辨率仍为 PARTIAL。

证据位置为 Workspace `reports/tests/multi-site-lightweight-round2/`。

- `2560x1440-native-import-preflight.png`、`1920x1080-window-native-import-preflight.png`
- 两种尺寸的组织结构、AP 布点设计和轨旁 AP 界面文件
- `2560x1440-native-import-conflict.png` 和 `1920x1080-window-native-import-conflict.png`，真实目标局点稳定身份不一致提示
- `native-import.jsonl`，记录预检行数、窗口尺寸和页面响应

直接从两次独立恢复后的局点 SQLite 核对，各有两个设计版本和一个设计点位。两个局点的独立工作簿字节 SHA-256 均与传输清单一致。

## 定向测试

- `python -m pytest -q tests/test_site_storage.py tests/test_site_storage_api.py -k "lightweight or engineering_package or staging_recovers or rolls_back_published"` 14 项通过。
- `python -m ruff check src/netconsole/services/site_storage.py src/netconsole/services/job_center/handlers/site_jobs.py tests/test_site_storage.py` 通过。
- `pnpm exec vitest run src/views/settings/SiteStoragePanel.test.ts src/platform/exportEntryAudit.test.ts` 43 项通过。Renderer TypeScript 和 Build 通过。
- 工作区布局检查通过。此变更为 L4，消费者涉及系统设置、文件导入、后台任务、设备档案及轨交视图。分支定向证据用于本轮交接，主线集成后仍须复跑登记的消费者套件。

## 原始样本与未完成事项

复查 Workspace、D:\study、重定向下载目录 D:\下载及用户授权的开发数据目录。唯一命中是第一轮的同名测试 ZIP，共 41,980 字节和一个局点，SHA-256 为 `8dbbe9c521bf6cf80939b2090c90c7e81ff7a4b32afe9b10ed04cd7b9c09ae61`。原九局点样本仍缺失，版本溯源、安全审计和新旧体积对账仍受阻。

独立工作簿是按局点数据冻结重新生成的快照。用户保存到任意路径的历史 Excel 没有局点级权威登记，未能确认或迁移任意外部旧工作簿原件。公共工程去重、全局终端配置的局点应用入口、实际进程强杀、1920×1080 显示模式及实机完整台账仍待完成。

PRODUCTION_DATA_MODIFIED=0，DATABASES_REMOVED=0。没有升版、打包和合并。
第三轮的事务恢复、历史原件与终端配置证据见 [第三轮专项报告](MULTI_SITE_LIGHTWEIGHT_ROUND3.md)。
