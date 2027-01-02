# V2-C10：设备任务中心独立交换机 LLDP

正式业务 worker `run_device_maintenance_collection` 的 H3C 交换机 `lldp` 分支保留既有目标筛选、命令白名单、分页、LLDP 解析及结果聚合。隔离验证可显式注入 `SwitchLldpV2Port`，执行真实 worker、真实分页器和真实 LLDP 解析器；只有连接是模拟通道。此切片不同于 C02 光衰任务的 LLDP 旁路，也不改全量交换机资产采集。默认入口仍保留原 Netmiko 与重试语义，未修改主服务或 API 装配。

V2 端点要求显式绑定一台交换机的旧设备键及 V2 UUID、旧局点键及 V2 UUID；数据目录必须是隔离 TEST 运行目录，持久化目标必须是独立 owner-private POSIX `v2-capture`。只允许 LLDP 的固定 list/verbose；不会选取现场目标、进入真实 Netmiko、隧道或读取凭据传给模拟通道。每个注入实例最多 32 轮，每轮两条，每响应上限 128,000 字节。逐次采样使用独立会话和代次。

V2 回执保存分页器提供的解码文本 `raw_output`，在输出清洗后的结果进入业务解析前，完整文本和相应校验回执已经写盘。该文本不是 SSH/Telnet 原始传输字节。list 必须先得到回执才会发 verbose；持久化失败停止解析并标记任务失败。取消时完整返回的数据仍先保存；第二条命令传输故障时，只用已持久化的第一条按原业务规则返回部分结果，不伪造第二条响应。

测试覆盖真实任务线程、实际分页/解析及真实磁盘回执、精确保留 CRLF / Unicode、第二条失败或取消不丢第一条、错误局点和任务类型拒绝。未连接现场设备，未修改正式数据库，未验证 Windows 存储与正式采集。

## 当前 V2 caller 契约

`read_integer_switch_lldp_readback` 是这条切片的一次性只读 backend caller；
它复用 `register_integer_switch_lldp_read_application`，只接受独立批准的整数请求、已发布 `run_id`、端口
身份和已封闭 `GenerationSeal`；注册时及每次读取都重新校验当前 source /
generation / device / address 绑定，调用现有分页服务，并通过已封闭 Raw
回执返回 `raw_sha256`、`raw_byte_count` 以及 Dynamic 的最新尝试、当前事实
和分页邻居。读取不创建、修改或补写任何数据。

该 caller 当前仍明确限制在隔离 `RuntimeMode.TEST`、`isolated_test` 数据
根和注入式采集链；它是可复核的 V2 隔离 caller/readback slice，不是已经
接入 Electron 正式产品入口或 `D:\NetConsoleData-dev-v2` 的生产采集路由。
正式 root 的 Dynamic 写入 lease、真实设备传输和 Electron 菜单接线留在后续
切片，不能由本切片的测试通过替代。

调用者在当前发布代次发生冲突、Raw seal 缺失或证据不完整时拒绝请求，
不会按站点名称、地址文本或模糊设备身份继续读取。

### Persistent FIT-AP target boundary

The Desktop host can hold a separate operator-approved FIT-AP target under
the existing protected collector lease. Admission compares the exact approved
AP address and role, the enrolled active AC parent, and both source-local
device bindings in the latest enrolled generation in one read-only Static
snapshot. A lookup by display name, an address alone, or a retired generation
does not admit collection. Later durable publication must keep the approved
integer pair and generation scope and recheck it if the lease was released.
The boundary does not grant network or write authority, start a product
collector, or replace the still-required Raw and Facts persistence proof.

A host optical caller can pass separately approved collection, Raw writer,
verified Raw reader and scoped fact writer capabilities. It persists bounded
response bytes before re-reading and parsing them, then emits only positive,
interface-scoped optical observations. Readback, scope or parse failures
remain visible and never clear previous facts. This does not provision these
capabilities or establish a production network or storage caller.

The optical caller requires a host resource sample and an explicit stop signal.
If stopped before capture, it opens no transport. Once response bytes arrive,
it completes Raw persistence and verification even after a stop. If stopped
or analysis is under resource pressure, it returns the verified Raw receipt
in the deferred outcome and publishes no new facts. The existing exclusive
site lease does not authorize parallel same-site captures.

The Desktop H3C optical port accepts a host-owned, already-open Netmiko
session and rejects a different endpoint before issuing the fixed read-only
diagnosis command. The port retains the decoded command response (including
echo and prompt where provided) for Raw capture and does not provision
credentials, open sessions, or grant connection ownership.

Native Dynamic projection revalidates enrolled scope under the existing
collector guard and holds independently pinned Raw, receipt and Dynamic
files. Only exact receipt bytes binding the payload, endpoint, integer
capture and host observation timestamp can publish. Positive per-interface
facts commit together, then cold-read back; an exact retry is idempotent
and stale or conflicting observations leave current values unchanged.
Only a freshly built integer site gets the optical table; a previously
existing Dynamic store without it is refused, not migrated on collection.
The host still provisions and authorizes the Raw/receipt pair independently.

The native optical capture entry takes an independently approved, existing
empty NTFS Raw/receipt pair and a matching host-owned H3C session. It checks
pair identities and emptiness before issuing the read-only command, then
flushes and verifies the received bytes and internally computed timed
receipt under the held collector guard. A stop during capture leaves a
verified receipt for separate projection and never writes Facts implicitly.
A retry cannot overwrite an occupied or partially written pair.

The authenticated integer Catalog can install a bounded current FIT-AP
optical endpoint on its closed four-domain lease. The endpoint is scoped to
the site and launch, requires explicit FIT-AP and address IDs, and pages by
interface with at most 100 rows. It hides outdated AC/source-generation
observations and preserves null optical readings as null. Static-only
selection cannot read Dynamic; switch readings and the established
twelve-column export are not supplied or altered by this route.

The integer Device Detail can embed the standalone `V2FitApOpticalPanel`
for a non-retired FIT-AP. Pass the selected Detail's site, launch, device
ID and visible management address entries. The panel requests only the
explicitly selected address, replaces each bounded page, cancels on scope
change, and distinguishes unavailable data from an empty page. It displays
measurement nulls without converting them to zero.

The formal Desktop switch LLDP projection requires already-present paired Raw
and receipt files with independent NTFS identities. It checks the exact
site/switch/source generation/address scope, receipt digest and observation
timestamp before parsing a completely framed response, including a known
header with no neighbors. Dynamic updates are atomic, read back, and reject
stale or conflicting evidence. A verified zero replaces the current list;
failed or malformed responses do not replace current facts. Reported
neighbor attributes are not joined to guessed device identities. Only fresh
site construction provisions the table; projection never migrates it.

The authenticated integer Catalog can add the current switch LLDP reader on
its closed Dynamic lease. The route binds site, launch, switch and address
IDs, checks the currently enrolled source generation, and pages at most 100
reported observations. Continuations belong to that exact receipt; a newer
observation invalidates the old continuation. Verified zero is an observed
empty result with its own timestamp; absent has no observation timestamp.
An unavailable store fails explicitly. A parse failure remains a producer
error and cannot overwrite or masquerade as verified zero.

A device detail can embed the standalone `V2SwitchLldpPanel` for an active
switch. Only the selected management address is queried. The panel cancels
stale site/launch/device/address requests, preserves receipt-bound paging
and displays verified zero with exact time separately from absent and
unavailable. Only reported neighbor attributes are displayed.
