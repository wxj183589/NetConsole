# 全局数据根

Electron `app.getPath('appData')/NetConsole-V2-Operator` 是 V2 的 operator authority，用于桌面控制状态和受控运行目录；它不是业务 DataRoot。业务四库、局点和 Raw 必须位于单独的 `NETCONSOLE_DATA_ROOT` 下。仅在专用测试账户启动，避免接触真实数据。已有目录异常时保留现场，不删除重建，不回退旧库。

[正式四库契约](../architecture/netconsole-v2/V2-INTEGER-FOUNDATION.md)中，`static.sqlite3` 管理资源，`dynamic.sqlite3` 保存动态状态，`tasks.sqlite3` 记录任务，`history.sqlite3` 保存历史事实与索引。`raw/` 保存原始证据。核对 `src/netconsole/backend/v2_product_closed_site_copy.py` 的文件清单。

## V2 Product 数据根事实源

Electron Product 配置要求显式、绝对的 `NETCONSOLE_DATA_ROOT`（或由受控调用方提供等价的 `resolvedDataRoot`），并拒绝位于项目/安装目录内的路径。`apps/desktop_electron/src/main/config.ts` 负责桌面侧校验，`backend-manager.ts` 将同一根注入 Backend；`PathResolver` 再把 `runtime/`、`config/`、`sites/`、`migrations/` 和 `staging/` 绑定到该根。

当前产品构建不引用 V1 `build/installer-data-root.nsh`，也没有源码证据证明 NSIS 已完成业务 DataRoot 选择和持久化接线。`src/netconsole/core/data_root_configuration.py` 中的 HKLM 读取器属于通用/迁移兼容能力，不是当前 Product 的独立启动入口。Windows 安装器如何把用户选择安全地交给 `NETCONSOLE_DATA_ROOT` 仍需 Windows 实机验收，状态为 `NOT VERIFIED`；在此之前不要把某个固定盘符、HKLM 指针或 `NetConsole-V2-Operator` 目录写成正式运行事实。

## 数据根选择约束

数据根选择界面应说明数据库、MR/MESH 原始日志、采集文件、报告和备份会持续增长，并在选择前完成路径可写、可重命名、SQLite 写锁、文件系统兼容性和可用空间检查；当前 NSIS 向导是否已经实现这套接线仍属 `NOT VERIFIED`，不能以本文件代替 Windows 验收。

候选根必须是绝对路径、可写、可被 SQLite 访问，且不在项目、安装目录或系统临时目录内。当前源码允许 C 盘或其他本地路径，并对系统盘、网络盘和可移动盘给出风险提示；实际 NSIS 选择、校验、持久化和升级迁移仍以 Windows 验收证据为准。任何安装器探测都必须限制在候选根内，不得读取、覆盖或删除既有业务数据库和 Raw。

运行时优先使用显式 `NETCONSOLE_DATA_ROOT`；未配置时 Product Electron 停止启动，不会静默切换到其他空根。便携版的程序目录旁 `data` 只有在显式便携模式和受控调用方提供 `portableAppRoot` 时才是允许例外；本审计未完成 Windows 便携版实际启动验证。

数据根初始化、升级、迁移和恢复不得删除、改名或覆盖用户已有数据库、Raw、日志或普通文件；任何不同根的迁移都必须通过受控 staging、校验和可回滚流程完成。具体 Windows 安装/升级行为目前不能以 Linux 证据替代，保持 `NOT VERIFIED`。

`app_root` 是程序和只读资源位置，`data_root` 是唯一的业务数据位置，`site_root` 是 `<data_root>/sites/<site_id>`。路径事实源是 `src/netconsole/core/paths.py`，运行时不得从当前工作目录、源码目录、安装目录或系统 Temp 推导数据根；用户明确选择的 C 盘或其他本地路径可以作为数据根。

源码、Electron 和打包 Backend 使用调用方显式提供的业务数据根；开发验收应使用与生产隔离的长期开发根：

```text
PRODUCTION_DATA = <explicit production data root>
DEV_REAL_DATA = <explicit isolated development data root>
```

开发根不是 fixture、备份或临时复制品。不得把它全量复制到仓库 `.local`、diagnostic、acceptance、validation、test-data、worktree 或 tmp。自动化测试使用单独的 `<repository-parent>\test-data\NetConsole\<run-id>`，不得读取生产或开发真实数据根。

根目录布局固定为：

```text
<data_root>
├─ config/                 # 应用配置、局点 Registry、storage-manifest.json
├─ sites/                  # 每个局点的数据库、raw、解析结果和业务文件
├─ runtime/
│  ├─ electron/            # userData、session、cache、crash dumps
│  ├─ logs/                # Backend/Electron 日志
│  ├─ temp/                # 受控临时运行文件
│  └─ locks/               # netconsole-backend.lock
├─ migrations/             # 迁移报告、备份和冲突保留材料
└─ staging/                # 可恢复的受控迁移暂存
```

Product 的事实源是显式 `NETCONSOLE_DATA_ROOT`；Electron operator authority 只保存桌面控制状态，不替代数据根。候选根必须是绝对路径、可写、可被 SQLite 访问且不在 Temp、仓库或程序安装目录内；系统盘、用户自定义 C 盘目录和非系统盘均可用。网络盘、可移动盘和临时介质会显示稳定性风险提示，只有磁盘不可访问、权限不足、文件系统不兼容或空间不足时才阻止继续。便携版程序目录下的 `data` 仅在显式便携模式下是例外。

## 磁盘选择策略

- 默认建议使用可用的非系统固定磁盘；不存在可用非系统盘时可推荐 `C:\ProgramData\NetConsole\Data`。这些是选择建议，不是当前源码已绑定的固定路径。
- C 盘始终是合法的数据根位置。界面提示“建议将 NetConsole 业务数据存放在非系统盘，以降低系统重装或系统盘空间不足造成的数据风险。继续使用 C 盘不会影响软件正常运行。”，但不阻止继续。
- 目录验证显示当前路径、所在磁盘、磁盘类型、总空间、剩余空间、推荐位置和风险提示，并执行读写、同目录重命名、SQLite 写锁及文件系统兼容性检查。
- 空间不足只提示并允许用户改选其他位置；程序升级、卸载、Portable 目录删除和迁移失败都不得清空历史数据或静默切换到空白 DataRoot。

自动化测试必须以 `RuntimeMode.TEST` 显式设置 `NETCONSOLE_DATA_ROOT=<repository-parent>/test-data/NetConsole/<run-id>`。未设置、直接使用测试根、或位于该根以外都会失败；测试结束仅清理自己的 `run-id`。源码真实开发验收由调用方显式选择隔离的开发根，不得用测试根替代长期开发 Authority。

Electron 在 `app.whenReady()` 前将 `userData`、`sessionData`、`cache`、`logs`、`crashDumps` 与 `temp` 全部重定向到 `runtime/`。同一根的主 Backend 使用 `runtime/locks/netconsole-backend.lock` 排他运行；锁记录 PID、启动时间、版本、可执行文件和数据根。仍存活的持锁进程不会被删除锁文件，陈旧锁由文件锁机制安全回收。

## 免安装版数据根（待 Windows 验证）

若正式包声明便携模式，必须由受控调用方显式提供便携标记和数据根；本仓库当前 Linux 审计未验证 `portable.mode` 文件、便携包首启或移动后恢复，因此以下内容只能作为验收目标：

- 默认模式使用 `<免安装程序目录>\data`。首次启动只创建必要目录、统一 Schema 的空数据库和无示例设备的 `default` 局点，不创建 Demo 局点、设备或模拟数据。
- 自定义模式在程序目录旁保存 `portable-data-root.json`，其中只记录用户明确选择的绝对路径。后续启动优先恢复该路径；配置损坏、目录不可用或无权限时直接报错，不创建替代数据库，也不静默迁移旧数据。
- 修改数据根不会覆盖、删除或自动合并旧根。旧根保持原样，只有用户明确执行迁移操作时才进入既有迁移流程。
- 便携版程序文件夹可以整体移动；未设置自定义根时，随文件夹移动的 `data` 仍是唯一默认根。安装版和免安装版使用同一 `config/`、`sites/`、`runtime/` 布局及 Schema。
- 便携目录不可写时提示用户选择其他合法目录；取消选择即退出。C 盘是合法选择，但安装器和界面优先提示非系统盘。
- 同一数据根由 Backend 的 `runtime/locks/netconsole-backend.lock` 排他保护，禁止不同程序实例并行写入。

V2 Product 的局点业务数据以整数身份底座规定的四库为事实源：每个局点必须使用 `static.sqlite3`、`dynamic.sqlite3`、`tasks.sqlite3`、`history.sqlite3` 及所属 `raw/` 证据，并由受控 Catalog/Runtime 选择当前局点。旧 `sites/<目录>/db/devices.db`、旧 Registry 或旧 bootstrap 只能作为迁移/兼容审计材料，不能成为 Product 查询或写入的回退权威；缺失、越界、身份或数据库校验失败时必须 fail-closed。

`config/storage-manifest.json` 记录 `format_version`、`data_root`、`installation_id`、创建/最近打开时间、schema 版本、最低应用版本、最近打开版本和最近迁移。遇到更高 schema、根不一致或版本不兼容时 Backend 停止启动；不可逆迁移必须先生成完整备份，并在开发版获得明确确认后才能执行。普通查询、界面调整和只读分析不会触发迁移。

旧数据迁移使用 `scripts/maintenance/migrate_unified_data_root.py`：复制过程使用 staging、SHA-256 和 SQLite `quick_check`/`integrity_check`，同路径异内容保留到 `migrations/conflicts/`，原目录在核验完成前绝不删除。迁移报告与已中断 staging 的回收记录都保存在 `migrations/`。
