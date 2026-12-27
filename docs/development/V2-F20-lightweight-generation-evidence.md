# NetConsole V2-F20：轻量包历史版本证据

> 本文件是历史版本/轻量包证据，不是当前 V2 轻量包规范。当前 Static/Raw/Facts/History receipt、校验和、导入边界以[当前生产运行模型](../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)为准；文中的 V1/V4/T10 只用于审计当时的兼容事实。

**基线：** `3e997f57198bc6325854af0f18f32aca2cb7455f`。**T10：UNVERIFIED。** 本次闭合真实旧导出器的拒绝/兼容证据，不把它计为“轻量包 V1 直接升级至 V5”。没有新增或改变生产格式、解析策略、导入行为或默认值。

## 先对齐版本层级

| 层级 | 从本地产品 Git 核实的含义 | 当前合同 |
| --- | --- | --- |
| 原轻量外层 V1 | `74fd53d372d1b3c9eabb425525d189960f34a374`（源码应用版本 `1.5.2`）实际生成 `netconsole-lightweight-package` / `format_version=1`，四业务模块 CSV/XLSX，并声明 `can_import=false`；原 reader 能预览而不能导入 | 当前产品明确退役该容器，拒绝导入，不尝试猜测迁移 |
| 旧完整迁移外层 V1 | `984aa7683b3fb54b35c80a333b4627179cb374c3` 历史上的 `netconsole-site-package` V1 是另一类容器；当前识别分支将该外层版本归类为完整迁移 | 不能用此 V1 代替真正的旧轻量输入 |
| 统一轻量外层 V4 | `6f2b69afe89216cb48adfb1400ff757c0bc21b81`（源码应用版本 `1.5.28`）实际生成 `netconsole-site-package` / `format_version=4` / `package_type=lightweight`，同时退役旧轻量容器 | `site_sync.PACKAGE_FORMAT_VERSION=4`；历史真实输出与现行 reader/worker 的这一合成用例实测兼容 |
| 内部 Schema | 上述原 V4 包的 `ap_design_engineering.schema_version=3`、`trackside_snapshot.schema_version=1` | `lightweight_site_database.MIGRATION_SCHEMA_VERSION=3`；产品轨旁子快照识别 1/2，现行再导出使用 2。不是外层 V5，也不代表全部轨旁字段迁移已验 |
| 多局点轻量归档 / 目标 V5 | 多局点 `export-lightweight-bundle/v2` 是聚合层。T10 矩阵列出 V5 目标，但遍历本地产品历史及当前 storage/schema 合同未发现对应轻量包 V5 契约、reader 或原始导出器 | 不用应用版本、H3C CLI V5、其他子 Schema 或自改头部替代 V5；本地源码可追溯，不代表已核验当年发布物或签名 |

现行产品说明：[SITE_PACKAGE_FORMAT.md](../storage/SITE_PACKAGE_FORMAT.md)。

## 真实产品调用与边界

两个原包分别由独立 Python 进程执行上述祖先提交自己的 `SitePackageService.export_site`/`inspect_package`，不使用当前导出器重写旧头，不拼装包体。仅从本地 Git 取所需代码，核对原模块路径与 Git blob、ZIP CRC、源局点 UUID，并保存输入 SHA-256 前后对照。种子全部是隔离 TEST 站点、合成设备/分组/FIT-AP 和文档保留 IP，不含真实记录、密码或凭据，未启用设备采集。若本地 checkout 缺原始祖先 Git 对象，专项明确跳过并提示提交号，不用伪造包替代。

- **原轻量 V1：** 原 exporter 产生四个业务模块实物，校对清单中所有条目及测试设备/AP 字段。原 inspector 返回预览；原 importer 直接拒绝（`SITE_IMPORT_UNSUPPORTED`）。当前真实 `/api/v1/sites/import/inspect` 与 `/api/v1/sites/import` 对同 UUID 已存在局点和未存在目标都返回 `SITE_IMPORT_VERSION_UNSUPPORTED`。直接经过正确隔离绑定的真实冷 Worker 同样拒绝。输入 SHA、既有目标元数据/业务 SQLite 主文件 SHA 和登记不变，无暂存/发布，无空站生成。这里是**入场拦截**，不是把未发生的 V1 发布描述成一次回滚。
- **原统一 V4：** 真实 HTTP 预览允许导入；实际后台 Worker 新建隔离目标；回读源稳定站点 UUID、设备 UUID/名称/IP、分组及站点、原 FIT-AP UUID/AC 关联/名称/IP/型号（FIT-AP 经产品 AC API 回读）。加入主机独有设备后原包重复导入，工程预检新增/更新为 0，已有业务 SQLite 的只读逻辑快照与元数据不变，无备份切换。SQLite 的 WAL checkpoint 允许改变主文件物理布局，逻辑等价不冒充相同字节。再通过实际导出 API/Worker 生成不同包 ID 的同局点包，实测仍为外层 4、DB 3、轨旁子快照 2。
- **故障注入只作用于新 V4 目标：** 独立 Worker 在新 SQLite 实际落到目标目录之后、登记成功之前才注入异常；隔离标记确认到达该边界。真实失败处理删除新目标且无登记、无剩余替换日志，另一现有 TEST 站的原 SQLite 主文件/元数据 SHA 及业务记录不变；未声称覆盖所有更新、断电或跨机失败形态。

## 复核与阻塞

- `python -m pytest -q tests/test_v2f_historical_lightweight_versions.py`：2 通过（Starlette 测试客户端的既有弃用警告）。
- 兼容回归：`tests/test_site_storage.py tests/test_v2d_lightweight_roundtrip.py tests/test_v2f_lightweight_ten_imports.py -k "lightweight or staging or publish_fails or new_site_failure"`：60 通过，63 未选中。
- 架构门禁：**12/12**。未访问 9/10 号线真实原始包、实机、Windows 或正式数据库；未做发布、包签名或跨电脑物理验收。
- T10 要完成，仍需明确 V5 指定的产品层级、版本合同及该 writer/reader 的原始出处，并明确如何把旧 V1 仅供查看的字段安全迁移。不能凭当前 V4 正例取消旧 V1 的拒绝，也不能从缺少 V5 证据推出某个未提供分支不存在 V5。
