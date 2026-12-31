# W333｜统一采集引擎增量审查

## 当前状态

**WAIT_ROG_IMPLEMENTATION**

当前远端 `nc-v2`：`9d2b3510358de1e63dd688dca97a763170a42bbb`；相对 W330 无新增生产提交。本轮不重复 W330 关于 Catalog/Ground 双控制面的审计。

## 待审查增量清单

收到 ROG 生产改动后，追踪实际 Product 调用链，而不是只检查新接口：

```text
Electron/Product entry
 -> Catalog/Ground owner
 -> Scheduler/CollectionEngine
 -> adapter/runtime
 -> Tasks/Session/Generation
 -> Raw receipt
 -> Facts/Current/History
```

| 生命周期 | 验收要求 |
| --- | --- |
| 接纳 | 每个 source/action 只有一个有效 owner。 |
| 有限采集 | 进入统一 Scheduler，不能旁路创建独立调度器。 |
| 长驻资源 | Syslog TCP/UDP 等 listener 有独立但明确的 owner 和排空边界。 |
| 指定停止 | 只停止目标任务，不误伤其他来源。 |
| 全局停止 | 覆盖所有 owner、线程、进程、Socket 和 writer。 |
| 排空 | `DRAINED`、`DRAIN_UNCONFIRMED`、失败状态不可混淆。 |
| 恢复 | 异常退出和冷启动不重复派发，不复活旧代次。 |
| Electron 退出 | 正常和异常退出都能留下可核验资源释放证据。 |

## 判定规则

源码存在或单元测试通过不能升级为 Product 接管。至少需要新增提交、对应测试结果和必要 Product/Windows 执行证据后，才可标记 `INTEGRATED`/`VERIFIED`。

## 当前结论

没有新增生产代码可审查，状态保持 `WAIT_ROG_IMPLEMENTATION`。发现新提交后只报告新增或改变的调用链、缺陷和回归，不生成重复的全量架构报告。
