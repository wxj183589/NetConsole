# W331｜采集引擎增量审查

## 增量结论

远端 `nc-v2` 实际 HEAD 仍为 `9d2b3510358de1e63dd688dca97a763170a42bbb`，相对 W330 无新增生产提交。因此没有新的主线证据可以改变 W330 的 `PARTIAL` 结论。本轮只记录当前仍然存在的剩余缺口，以及未集成分支不能替代主线证据的原因。

## 当前主线实际控制面

### Catalog Product

```text
v2_persistent_catalog.py:721-738
  -> CollectionScheduler
v2_persistent_collection_admission.py:69-84,140-200
  -> run_catalog_collection / owner callback / Raw receipt
v2_persistent_catalog.py:1348-1382
  -> optical / switch / MR-MESH / AC resource / diagnostic routes
```

### Electron/Ground

```text
backend/electron_runtime.py:237-289
  -> backend/api/main.py:768-817
  -> GroundUnattendedSupervisor
  -> supervisor.py:155-168
       GroundTaskScheduler
       DeepMrCollectionScheduler
```

`GroundTaskScheduler` 和 `DeepMrCollectionScheduler` 不是 `CollectionScheduler` 的别名，也没有当前主线证据显示两者通过同一个 owner registry、drain witness 和 recovery contract 统一登记。

### Syslog

`src/netconsole/services/ground_unattended/syslog_runtime.py:1483-1509` 有 TCP/UDP listener 启动，`:1602-1779` 有停止、线程、Raw writer 和压缩 worker 清理路径。`src/netconsole/backend/v2_persistent_catalog.py:3844-3979` 有 Catalog 侧 drain 状态门禁。

这些是 CODE 证据；没有 Windows Product 日志证明 TCP/UDP 端口、线程、进程、句柄在正常退出、指定停止、异常退出、重绑定和冷启动后真实释放。

## 未集成分支不能改变结论

- A203/D198 的部分提交修改了 Catalog 读入口和退出逻辑，但未进入 `nc-v2`。
- D198 tip 本身还没有后端 FIT-AP catalog API 文件；其 Renderer 明确是 pre-activation consumer。
- PR #163 split Product 只读路径不安装完整 collector，不能作为统一采集引擎已经接管 split site 的证据。

## 剩余缺口

### P1-COLLECTOR-01｜控制面唯一性未证明

需要在正式 Electron Product 下记录每个 source/action 的 owner、scheduler、task/session/generation、stop token 和 resource lease，证明同一来源不会被 Catalog 与 Ground 重复接纳。

### P1-COLLECTOR-02｜全局 stop/drain/recovery 未形成跨控制面见证

Catalog 有 `DRAIN_UNCONFIRMED` 和 shutdown probe；Ground 有自己的 supervisor/deep scheduler 状态。当前没有证据证明全局停止覆盖二者，也没有证据证明异常退出后的恢复只会由一个 owner 重新派发。

### P1-COLLECTOR-03｜Syslog Product/Windows 资源释放未验证

源码清理不能替代原生运行证据。至少需要保存双协议端口、线程、进程、文件句柄、Raw receipt、Facts/History 对账和冷启动重绑定记录。

## 不应重复开发

当前已有 `CollectionScheduler`、Catalog owner、Raw receipt 和 shutdown probe；不应新建第二个 Catalog scheduler。优先由 ROG 冻结 Catalog/Ground ownership matrix 和统一 drain/recovery witness，并在 Windows Product 采集证据中闭合。

