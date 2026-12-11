# NetConsole 第三阶段外部验收资源清单

更新时间：2026-12-11
基线：`github/main@be137b9de6e526e7f9fd50900587cb8940d4dde5`
说明：本清单只登记外部依赖和可执行的验收动作，不把模拟、回放或静态检查升级为现场通过。

| 事项 | 当前状态 | 缺少的资源/授权 | 提供后动作 | 验收标准 | 对应 PR |
| --- | --- | --- | --- | --- | --- |
| GitHub Actions 与 PR Review | PARTIAL | #138 新提交后的完整 Actions 结论；Review/Thread 仍需继续监控 | 读取最新 head、workflow、job 日志和线程；仅修复新增真实问题 | blocking jobs PASS；无新增失败、冲突或 unresolved thread；六个 PR 仍按独立范围验收 | #138–#143 |
| Electron 真实 GUI | PARTIAL | 任务详情/日志/结果的设备任务样本；设计编辑/发布/恢复的隔离写入会话 | 已完成真实开发根冷启动、组织结构读回、AP 设计读回、视图控件和截图；补齐安全隔离的剩余交互 | 数据读回与 API 一致；布局无裁切；失败状态和草稿/发布/历史恢复可操作 | #139/#140/#143 |
| Excel/WPS GUI | NOT VERIFIED | Excel/WPS 桌面会话；原始 190-AP 工程工作簿 | 打开导出文件、Save As、关闭重开、读回 15 列、筛选、冻结、格式和公里标精度 | Excel/WPS 原生打开和保存均成功；结构、数值精度、左右线/场段分类不变 | #143 |
| 独立 Windows 安装生命周期 | BLOCKED | 独立 Windows VM；独立系统盘/数据盘；全新 DataRoot；非生产/非长期开发路径 | 在 VM 中运行 `scripts/acceptance/windows_installer_lifecycle.ps1 -Execute`；执行首装、升级、Repair、卸载、重装并保存报告 | DataRoot 指针、用户数据保留/清除策略、回滚、日志和权限均符合脚本预期；宿主 HKLM 不变 | #142 |
| Comware V5/V9 现场设备 | NOT VERIFIED | 授权只读 V5 AC、V9 AC/交换机及可脱敏原始回显 | 按字段清单执行 AP/Radio/AP Group、无线业务、Mesh、LLDP、接口和身份映射回放；不发送配置命令 | V5/V9 现场输出与解析器字段逐项一致；超时/断连有明确失败状态 | #141 |
| AP 工程权威资料 | BLOCKED | 原始 190-AP 工作簿、CAD/图纸、正式站名和公里标控制点资料 | 补跑历史几何 skipped 测试，核对 15 列导出、左右线、车辆段/停车场、点位编号和里程标 | 不猜测工程位置；设计点位稳定 ID、版本、草稿/发布和实际关联可追溯 | #143 |
| HZL10 67 条未匹配资料 | PARTIAL | 对应 AC FIT-AP 信息、Identity/LLDP 原始证据或现场采集回显 | 按 `D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\unmatched-lldp-20261210.csv` 的 lldp_id 逐条复核；仅唯一精确证据才写关系 | 67 条均有可追溯分类；无猜测、伪设备、人工关系覆盖；重复执行和撤销保持幂等 | #139 |
| Task DB `db.zip` | PARTIAL | Electron Task Center、逐查询读量、并发锁等待和多局点样本 | 保持隔离 `tasks.db`，补做真实 GUI/并发测量 | 列表/详情/事件/结果/日志数据完整；EXPLAIN、SQL 次数、读量和锁等待有同数据集证据 | #140 |

## 当前已具备的本地资源

- HZL10 开发库只读 Authority：`D:\NetConsoleData-dev\sites\hzl10\db\devices.db`。本轮未写入。
- Task DB `db.zip`：`D:\NetConsoleData-dev\sites\hzl10\db\db.zip`；分析副本：`D:\study\NetConsole-Workspace\reports\maintenance\task-db-audit-20261211\dbzip\tasks.db`。
- 安装器脚本：`scripts/acceptance/windows_installer_lifecycle.ps1`，默认只读计划模式。
- 原始 190-AP 工作簿当前未提供，因此历史几何测试保持 `skipped / NOT VERIFIED`。

## 安全边界

外部资源提供前，不同步或覆盖 Production，不复制完整真实数据根，不连接现场设备执行写操作，不在宿主机运行安装器生命周期，不修改 HKLM。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
HKLM_MODIFIED=0
INSTALLER_EXECUTED_OUTSIDE_VM=0
UNAUTHORIZED_DEVICE_WRITES=0
```

## Phase6 当前状态（2026-12-11）

本节区分软件生成数据的应用兼容性与原始工程资料/现场资源验收；前面的 Phase5 状态保留为历史记录。

| 事项 | 当前状态 | Phase6 证据 | 仍需外部输入 |
| --- | --- | --- | --- |
| #139 HZL10 805 条关系 | `READY_FOR_MERGE_RECOMMENDED` | 805 条精确关系、唯一 MAC、端口/AC/交换机关联、历史/审计/幂等和 Electron 组织结构读回通过 | 67 条 `AC_FIT_AP_INFO_MISSING` 的权威 AC/FIT-AP 身份；不阻断 805 条交付 |
| #140 Task DB 软件链路 | `SOFTWARE_ACCEPTANCE=PASS` | 隔离 Electron 任务详情/日志/结果/1400 条大型结果、多局点同 ID、163 Python + 47 Renderer + 5 Electron；PR #140 已 Ready for Review，CI 等待新 run | 精确 page-read bytes 不可得；4 条历史结果待授权维护评估 |
| Excel：软件生成隔离导出 | `GUI_COMPATIBILITY=PASS` | NetConsole 软件生成 workbook；Excel 原生打开、15 列 `轨旁AP业务`、筛选、冻结窗格、中文表头、SaveCopyAs、关闭重开均通过 | 原始 190-AP 工作簿仍未提供 |
| WPS：软件生成隔离导出 | `GUI_COMPATIBILITY=PASS` | WPS Spreadsheets 原生打开同一隔离 workbook；7 个工作表、15 列、筛选、冻结窗格、中文表头、SaveCopyAs、关闭重开均通过 | 原始 190-AP 工作簿仍未提供 |
| 原始 190-AP 工作簿 | `WAITING_FOR_ORIGINAL_ENGINEERING_WORKBOOK` | 当前仅有软件生成隔离样本，不冒充 190-AP 工程资料 | 含 190 个 AP、原始工作表、15 列、左右线/车辆段/停车场/公里标和版本信息的权威文件 |
| AP 设计 Electron | `SOFTWARE_PARTIAL` | 1920×1080、2K、左右线、筛选、定位、缩放/平移、图层和侧栏已有截图/读回；未发现需新增修复的可复现缺陷 | 用户集中验收编辑、草稿、发布、历史恢复；工程资料缺口仍待提供 |
| 昌达/915/36 个工程点位 | `WAITING_FOR_AUTHORITY_DATA` | 未猜测、未填充伪数据 | 权威点位、正式运营名称和库内/过渡点位资料 |
| #141 Comware V5/V9 | `DEFERRED_BY_USER` | 保留既有 PR、代码和报告 | 不安排现场设备或新增任务 |
| #142 Installer/DataRoot | `DEFERRED_BY_USER` | 保留既有 PR、代码和报告 | 不安排独立 Windows VM 或新增任务 |

### Phase6 软件生成工作簿证据

隔离文件：`D:\study\NetConsole-Workspace\reports\acceptance\phase6-20261211\excel-wps\netconsole-trackside-ap-isolated-export.xlsx`。原生 round-trip 文件为 `excel-roundtrip.xlsx` 和 `wps-roundtrip.xlsx`。该样本用于验证软件导出与桌面表格应用的打开/保存/重开兼容性，不代表原始 190-AP 工程资料的字段真实性、点位完整性或公里标验收。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
PRODUCTION_WAL_SHM_MODIFIED=0
HKLM_MODIFIED=0
UNAUTHORIZED_DEVICE_WRITES=0
UNAUTHORIZED_PR_MERGES=0
```
