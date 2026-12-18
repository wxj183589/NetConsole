# V2-C / C00：隔离 Backend 的仓库读取入口

这是 NC 的现有 FastAPI 服务，不是数据导入器。默认的 Server/Desktop 不注册 V2 路由，也不查找或创建 V2 数据库。验证使用真实应用工厂、生命周期和 HTTP 请求；仅数据为合成。此阶段未替换生产设备详情、任务中心、历史查询或 Windows 采集入口。

在受信任的隔离环境中，已有 V2-B Shadow 后，设置：

- `NETCONSOLE_RUNTIME_MODE=test`、`NETCONSOLE_ALLOW_PRODUCTION_WRITE=0`。
- `NETCONSOLE_DATA_ROOT` 为隔离测试运行目录下的 Backend 活动根；不要使用正式或真实开发数据根。
- `NETCONSOLE_V2_REPOSITORY_ROOT` 为同一工作区的独立 `test-data/NetConsole/_runs/<task>/<run>/v2-shadow` 绝对路径，不得覆盖、包含或位于活动根内。
- `NETCONSOLE_V2_SITE_UUID` 为目录中四域已登记的规范站点 UUID，不由客户请求指定。
- 若不是默认 Schema，需要显式选择 `NETCONSOLE_V2_REPOSITORY_PROFILE`（`base`、`foundation`、`legacy_history` 或 `foundation+legacy_history`）；不猜测版本。
- 在已有开发环境执行 `python -m uvicorn netconsole.backend.api.main:create_isolated_v2_app --factory --host 127.0.0.1`。仅在隔离云环境内回环使用，不暴露此服务。工厂不会创建 Shadow；缺少任一域、站点错误或 Schema 不匹配时拒绝启动。

## 两个产品入口

1. `GET /api/v2/sites/{site_uuid}/repository`：通过 Repository 只读打开 Static、Dynamic、Tasks、History，核对各自站点和 Schema 后返回版本；不扫描或计数业务表，不声称跨库事务或全量完整性验证。
2. `GET /api/v2/sites/{site_uuid}/observations/{source}/{session}/{generation}/{sequence}`：主键精确查找 History/Catalog 记录，返回来源、类型、原始对象长度和登记 SHA-256，不输出文件路径或原始内容，不把摘要当作已经读取、复核了 Raw 实体的证明。

已配置的局点以外返回 404。没有观测亦返回 404，而不是补成离线或 0。运行期仓库校验失败返回 503。只读访问不会触碰 Shadow 中任何文件的内容。旧自动采集、SSH Relay 及采集任务自动恢复在该隔离工厂内走已有禁用采集分支；这不是产品所有旧接口的访问控制，不得用于现场或公开服务。

回退：停止隔离进程，移除三个 `NETCONSOLE_V2_*` 变量，使用原来的产品启动入口；不搬迁数据、不改生产 Schema。真实 UI 与 H3C Raw 写入各由后续对应集成项验证。

## 四域业务读取

同一服务还开放三个按键定位的只读业务入口（均在同一站点前缀下）：

- `/bindings/{authority}/{incarnation}/{domain}/{local_id}`：Static 返回相应设备稳定 UUID；不可用一个局部整数跨电脑推断身份。
- `/streams/{source}/{session}/{generation}/batches/{first}/{last}/receipts`：Tasks 在同一只读事务中返回精确批次范围已有的各阶段回执摘要；不推算缺少的阶段。
- `/streams/{source}/{session}/{generation}/current/{kind}/{subject}/{parser}`：Dynamic 返回指定流、类型、对象、解析器的最新投影、实际观测序号；对应的 History/Catalog 观测必须可见。保留 NULL 与 0 的区别。不推断跨流时间顺序，不为缺失数据补状态。

## 性能基线复现

Linux 云端，项目依赖及 PYTHONPATH 指向本 checkout；显式设置 `NETCONSOLE_RUNTIME_MODE=test`、`NETCONSOLE_ALLOW_PRODUCTION_WRITE=0`，执行 `python scripts/dev/benchmark_v2_product_repository.py`。脚本只在 canonical 测试目录新建/回收自己的合成夹具，输出结构化计时与校验值。600 个 ASGI 请求不等于经过网络、设备、Electron 或全量历史数据。见 [基线 JSON](../testing/v2-c00-cloud-product-baseline.json)。

## 产品 H3C Raw 证据

C02 的独立 POSIX 夹具由 `NETCONSOLE_V2_H3C_CAPTURE_ROOT`（已有私有 TEST 工作区）和 `NETCONSOLE_V2_H3C_SITE_KEY` 成对配置。已有 V2 Backend 可通过 `GET /api/v2/product-sites/{product_site}/command-evidence/{session}/{device}/{sequence}` 查询已经发布的单条命令记录。接口**使用原产品局点/会话/设备键**，不推断这些字符串与 V2 UUID 的绑定。无此可选配置则查不到命令记录。

读取检查站点、会话、设备、序号、制品完整性、原始文本字节长度与摘要，再返回有限元数据；不返回命令、回显或路径，不创建或锁定任何 Raw 文件。有响应的空文本和无响应的失败分别返回 SHA-256(空字节)/0 与 null/null。此处实际复核的是**已解码 CLI 文本的 UTF-8 表示**，不是 SSH/Telnet 传输字节，不是模拟设备以外的现场验收。不完整/损坏的已发布记录拒绝出证；完整性为本地字节自校验，不代表有外部签名或发送方可信 SHA。

独立进程启动验证：`tests/test_v2_product_repository_api.py::test_real_isolated_uvicorn_starts_on_loopback_and_shuts_down` 从操作系统分配独占 127.0.0.1 监听套接字，启动 Uvicorn 工厂，使用真实 HTTP 读取站点四域并核对启动/关闭生命周期。该项证明 Linux 云端 Backend 可启动、响应及退出；不等于 Electron、Windows 或现场设备验收，上述计时仍是 ASGI 微基准。
