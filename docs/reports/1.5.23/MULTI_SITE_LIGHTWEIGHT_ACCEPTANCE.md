# 多局点轻量迁移包专项验收

**总状态 PARTIAL**

本页保留第一轮证据。第二轮原生导入、工作簿、工程附件及异常事务结果见 [第二轮专项报告](MULTI_SITE_LIGHTWEIGHT_ROUND2.md)。

| 项目 | 状态 | 本轮证据 |
| --- | --- | --- |
| 源码版本与旧导出风险 | PARTIAL | 源码与 Electron 元数据为 1.5.23。旧后端缺少 v2 路由时无法由新版 Renderer 调用旧导出。原始样本的生成进程尚未确认 |
| 单局点和部分多局点导出 | PASS | 分离 SQLite、包结构、选中范围、SHA-256、损坏包拒绝经隔离测试 |
| 设备、组织结构、设计数据恢复 | PARTIAL | 隔离恢复核对了分组 ID、正式站名、工程名、节点布局、AC 服务、FIT-AP、发布版、草稿及设计关联。尚未覆盖完整生产 Schema 样本、图纸和附件 |
| 设置与轨旁 AP | PARTIAL | 表格设置随包迁移，轨旁数据库业务投影带内容哈希。全局终端配置、独立工作簿及真实台账恢复待验 |
| 增量与幂等 | PARTIAL | 同包和同事实重复恢复无重复行。发布更新正确，过期预览拒绝后原版本仍在。数据库锁定、进程中断和全部业务域并发写入待专项验收 |
| 凭据排除 | PARTIAL | 合成设备密码字节和 WPS 解析调用经测试。原始包的实际安全字段和自由文本待核查 |
| 实机与尺寸 | PARTIAL | Windows 源码 Electron 在 2560×1440 显示器及 1920×1080 窗口验证选择界面。原生另存为生成单局点外层 ZIP。通过 Electron 中的真实 Renderer API 完成三选二落盘、内包预检和新局点恢复。原生导入、重启和冲突恢复尚未完整取证 |
| 九局点新旧体积 | PARTIAL | 缺原始样本，待同源对账 |

## 定向测试

- Python 局点存储及 API 定向 11 项通过，覆盖新数据集恢复、发布更新、幂等、部分选择、包缺失及校验失败。
- Renderer SiteStoragePanel 35 项通过，独立 TypeScript 检查和 Renderer Build 通过。构建仍提示控制台高亮 CSS 与大型 chunk 警告。
- Electron IPC 局点包类型过滤 1 项通过。范围为文件选择配置。
- 工作区布局检查通过。未执行全量回归、全量打包或产品升版。

## Electron 证据

隔离源码 Electron 健康检查返回版本 1.5.23、development 环境、production_write_allowed=false。界面显示运行于 0273a75a 的工作树改动。证据目录为 Workspace 的 `reports/tests/multi-site-lightweight-20261207`。

- `electron-2560x1440-display.png` 为原生最大化窗口的 Renderer 截图。
- `electron-1920x1080-window.png` 为同一显示器上外尺寸 1920×1080 的原生窗口截图。
- `electron-selected-fixture.zip` 由该实例的真实后端生成。外层格式 2、后端 1.5.23，共 78,352 字节。ZIP 校验通过，成员包含 demo 和 fixture-b。fixture-c 未进入包内。
- Windows 原生另存为在 Workspace 的 `test-data/NetConsole/hz9-phase2101-roundtrip` 生成 41,980 字节的测试包，外层格式 2，只有一个内包。该文件与原始样本同名，清单时间和成员数证明它属于本轮实机测试。
- 通过真实 Renderer API 检查 `electron-fixture-b.zip` 的六个域标记与数据库快照版本后，恢复到独立 ID fixture-restored。导入任务进入 COMPLETED，局点注册表可查询到恢复结果。

测试使用 Workspace 内独立生成的数据根。PRODUCTION_DATA_MODIFIED=0，DATABASES_REMOVED=0。真实开发数据未用于写入验收。
第三轮的事务恢复、历史原件与终端配置证据见 [第三轮专项报告](MULTI_SITE_LIGHTWEIGHT_ROUND3.md)。

## 第四轮验收

正式包环境自检和局点与数据管理现为「软件说明与维护」下的独立工作区页面。页面沿用系统设置的 Feature 权限，旧局点管理链接继续跳转。原生选包、预检、提交及实际显示模式以 [第四轮报告](MULTI_SITE_LIGHTWEIGHT_ROUND4.md) 为准。源库、迁移包和恢复库的合成样本对账见 [对账数据](MULTI_SITE_LIGHTWEIGHT_ROUND4_RECONCILIATION.json)。
