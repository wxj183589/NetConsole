# W311–W312 ROG Action Items

基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`  
目标：将本轮静态审计缺口拆成可执行的主线集成/验收任务；不要求重复已有功能开发。

## 建议优先级

### ROG-01：主线集成状态收口（优先）

1. 对 A188、B214、C192/C193、D194、E211、F200 逐分支做 cherry-pick/patch-equivalence review。
2. 保留 A187、F199 已在主线的等价实现，不重复开发。
3. 解决身份、地址代次、Offline MESH stop、H3C parser 等冲突后，在新的主线 SHA 重新运行对应测试。
4. 输出每项 `PUSHED / INTEGRATED / VERIFIED`，不要只以分支存在作为完成。

### ROG-02：Syslog TCP/UDP 混合资源产品验收

在隔离 Windows Product + 四库目录中执行：

1. TCP-only、UDP-only、TCP+UDP 正常启动。
2. 单协议 bind 失败及 retry-missing。
3. 运行中 stop、全局 shutdown、Electron 异常退出。
4. 记录 listener owner state、Task/session/run、Raw receipt、Facts/History close。
5. 记录 TCP/UDP socket、listener thread、file handle 的前后快照。
6. 证明失败不覆盖已确认 Current，未确认 drain 不显示成功。

验收入口：`src/netconsole/backend/v2_persistent_catalog.py:2063-2150`；实现：`src/netconsole/backend/v2_product_runtime_syslog.py:36-443`。

### ROG-03：十类业务 Product 路由闭环运行矩阵

对 W311 十类业务各执行至少一条真实 Product 请求：

```text
Renderer/Electron -> authenticated API -> owner -> shared scheduler/runtime
-> Tasks + Session/Generation -> Raw receipt -> Facts -> Current/History
-> readback/export -> stop/recovery
```

要求每个业务附：request/response、Task ID、Session ID、Generation ID、Raw receipt digest、Facts/Current/History locator、错误和资源释放证据。只执行一次路由或只读列表不能标记 FULL。

### ROG-04：生命周期异常矩阵

在不使用真实用户数据的隔离目录执行：

- 正常启动、重复启动。
- 单源停止、全局停止。
- 排空超时，保持 `DRAIN_UNCONFIRMED`。
- collector/writer 异常退出。
- 多源并发、单源失败其他继续。
- Electron 异常退出与冷启动 recovery。

每项应同时核对 Task state、Raw receipt、Facts、Current、History、scheduler active/parked state、process/socket/file handle。不能用 `STOP_REQUESTED` 替代 `STOPPED`。

### ROG-05：FIT-AP / trackside / offline MESH 专项回归

在已集成的最新主线执行：

- 同一 FIT-AP DHCP 改址不改变整数身份。
- 不同设备复用 IP 不合并 Current/History。
- 设备替换继承物理位置但不继承错误身份。
- LLDP 地址代次不把旧邻居写入新 Current。
- Offline MESH exact stop 不创建/保留错误 retry task，Raw/History 可追溯。

相关分支未进入当前基线，故本轮只登记为集成/回归任务，不重复编写实现。

### ROG-06：测试环境与入口治理

1. 在项目规定的 Python 环境安装/启用 pytest；不要在本审计环境全局补装。
2. 运行 Python Product tests，并记录真实命令、数量、失败和 skip。
3. 安装/启用 Electron/Renderer 项目声明的 pnpm 依赖后，运行对应 Node/Vitest/TypeScript tests。
4. Windows 运行不能由 Linux 替代；Electron host 证据不能由 browser screenshot 替代。
5. 对 `CollectionEngine()` 的 TEST/OFFLINE consumers 做 Product bundle static import + package smoke，确认不进入正式 runtime。

## 不建议 ROG 重复开发的内容

- 不要再建立第二个 Scheduler/Owner/CollectionEngine。
- 不要重复实现 `DRAIN_UNCONFIRMED`、park/release、exact Raw receipt 或 existing runtime owner 已具备的 identity checks。
- 不要以增加测试数量代替真实 Product/Windows 证据。
- 不要因为测试目录仍有旧/离线 fixture 就删除有效历史解析规则；先确认是否进入 Product package。

## 交接格式

ROG 返回每项结果时建议包含：

```text
主线 SHA:
场景/业务:
入口与命令:
Tasks/Session/Generation:
Raw receipt:
Facts/Current/History:
资源释放快照:
状态: PASS / FAIL / SKIP / BLOCKED
证据文件:
```

CW 收到这些日志后可独立复核：区分测试缺陷、代码缺陷、环境阻断和契约不明确，不将未执行项改写为 VERIFIED。
