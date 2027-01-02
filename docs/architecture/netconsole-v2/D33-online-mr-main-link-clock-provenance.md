# D33：Online MR 主链路时钟来源不再混标

固定基线 `c9b6ac518b5761e0a7acfeee2dde51b69c314a53`，源码和回归检查点 `143786c43678145e34fad1f24020459afb13ad73`。范围仅主链路的已解析业务读取和对应产品界面，不是时钟校正、现场延迟测量或 T06 全项验收。

## 产品行为

真实入口为轨交 → 车载 MR 归档回放 → 主链路信息 → `queryOnlineMrBusinessTable('main_link')` → `GET /api/online-mr/sessions/{session_id}/business-table?table=main_link` → `OnlineMrQueryService._business_main_link_rows`。旧 `mesh_link` 别名仍写回标准 `main_link`。原 `device_time` 值包括旧版的采集前缀回退，为兼容仍完整保留，**该键本身不是设备报告时间证明**。

仅主链路每行加一个 `time_evidence` 对象：

| `basis` | 解释与显示 |
| --- | --- |
| `device_report` | 只在已存来源为 `device_clock`、单行且受限的留存报告钟符合原 H3C 格式、日期和时间有效，且与同一已存行的旧解析时刻一致时，返回原钟文本。显示“设备报告 [原钟]；采集前缀 [已保存值]”。原文中的 UTC/CST 仅原样显示，不推断实际时区或修正偏差。 |
| `collector_prefix` | 已存来源明确为采集前缀、值有效、且没有冲突原钟。显示“采集前缀 [原值]（设备时间未知）”。不会将前缀当作文件接收、设备观察或可靠校准时间。 |
| `unconfirmed` | 旧库缺来源、伪时钟、衍生来源、形状无效、冲突等。没有可确认的设备报告值。新界面如有兼容值显示“兼容时间 [旧值]（来源未确认）”，完全缺失显示“时间未确认”。 |

新 Renderer 同样可打开旧后端无 `time_evidence` 的行，并按来源未确认显示。旧 Renderer 可继续解析已有字段；没有更新的旧界面本身仍按旧方式命名，不能声称已修复其显示。新界面的共用表格 key `device_time`、持久配置和默认无客户端排序设置保留；服务端 ACTIVE 过滤、范围与 collector_time/原有次序和分页完全没动。原时钟读取函数被原样提取复用，没有加新的时区或时间修正规则，不改 Schema、已存原始时间、`link_detail`、曲线或回放其他表。

## 验证证据

- 真实 FastAPI＋隔离 SQLite。原始合成日志经既有重建，包含同一采集前缀下两条独立对端，设备报告早 5/6 秒（UTC/CST 字面保留），缺设备报告、非法日历报告、原文与历史投影冲突、无来源的历史行。覆盖缺来源列的旧 SQLite、历史别名、限定窗口、跨页同秒不丢行和越尾空页。读取后旧 SQLite 文件和原始日志字节原样。
- 实际挂载 OnlineMrAnalysisView 与生产 NcDataTable/Element Plus，点击真实主链路 tab；验证六种样本显示正文字串（包括新/旧 DTO、未知空值）、两条同秒记录保留、列注册现状及其他业务页正常。UI 测试以合成 API 夹具驱动；不是 Windows/Electron 整机验证。
- 在接入同一合成记录后，从固定基线加载原 query/诊断解析/时间模块，逐项走 7 个实际 HTTP 请求。旧响应内容 canonical SHA-256 `7b57bb104549e1dc07b5c69f514f835c92572b23e83fc6c9d4385291a2bfb8a8`；新版只移除已单独断言的新证据键，再对所有旧字段、行、顺序及分页元数据比较，摘要完全一致。新版完整响应 SHA-256 `cc0a5846a9ccba355be5c4d1497c820c8d5ad496824f777eb914b1b0c4bdba24`。请求 HTTP 200 和 envelope `ok` 两臂同时校验。
- 重连后在已提交检查点串行重跑：定向 Python 67、Vue 7 文件/70、`vue-tsc --noEmit -p tsconfig.app.json`、Ruff、架构门禁 12/12 均通过。未把云机中断前未结束的宽套件计为通过。
- 仅云端隔离 TEST，没有原始用户包、现场、本地 Windows、正式库、打包或发布。同口径产品物理行 493,139→493,193（+54）。运行时未公开子智能体本次的实际模型/推理档位，不推测。

复跑：设置 `NETCONSOLE_RUNTIME_MODE=test NETCONSOLE_ALLOW_PRODUCTION_WRITE=0 NETCONSOLE_COLLECTION_MODE=disabled` 以及显式隔离 `NETCONSOLE_DATA_ROOT` 后，受管 Python 运行 `python -m pytest -q tests/test_d33_online_mr_main_link_time.py`；受管前端依赖运行 `vitest run src/views/rail-transit/OnlineMrAnalysisView.test.ts`。其它切面可能仍有旧时刻标签，需按各自读路径验证，不将本修复外推为全部 MR 时间问题已关闭。
