# Phase 5.8.7 Renderer 保留内存

## 基线复现

复用 Phase 5.8.6 的导航操作与随机种子 586。源码 Electron 基线在 500 次导航后保留 1,365,756,556 字节 JS Heap Used、1,421,594,624 字节 JS Heap Total、446,355 个 DOM 节点、137,493 个 JS 监听器和 2,529,411,072 字节 Renderer 工作集。本次首次刷新成功，刷新后强制 GC 回到 30,430,412 字节和 3,619 个节点。Phase 5.8.6 的崩溃码为 `-2147483645`，历史崩溃缺少原生栈。

单独 15 次无线综合看板往返，空闲并强制 GC 后的 JS 保留量从 52,913,664 增至 125,363,692 字节，DOM 从 6,480 增至 35,916 个。多路由分批后的强制 GC 保留量达到 1,941,778,584 字节。

## 引用链与修复

保留堆显示 Vue runtime 的 `currentBlock` 强引用旧 VNode、组件、响应式 effect 和 DOM。最短强引用链从 `Window.__VUE_INSTANCE_SETTERS__` 经 Vue runtime 闭包进入 `currentBlock`，涉及 52,105 个 detached native nodes 与 38,629 个 ReactiveEffects。

用 CDP 在首次无线综合看板导航时记录 Vue block 打开调用，确认单个 runtime。Element Plus 为识别嵌套列，以 `$index === -1` 和空 `row` 调用默认插槽。该次探测调用了公共表格中的业务单元格，格式化抛错由 Element Plus 捕获，Vue 渲染块因此未关闭。重复导航持续向保留数组写入新引用。

`NcDataTable` 在默认和展开行的单元格入口跳过这个探测索引。真实 Element Plus 测试在基线得到索引 `[-1, 0]`，修复后只执行实际数据行索引 0。公共表格、路由缓存及布局相关定向回归 24 项通过。

## 证据

- Workspace `test-data/NetConsole/phase587-memory-baseline/exact-500-warm.jsonl` 记录历史序列复跑。
- 同目录 `routes-gc-profile.jsonl`、`routes-live.heapsnapshot`、`routes-live-retainers-stream.txt`、`block-entry-probe.txt` 记录跨路由保留、完整堆和首个触发点。
- 最终源码 Electron 记录使用 `scripts/dev/renderer_stability.mjs`。该脚本记录 JS Heap、DOM、监听器、Renderer 工作集、并发 HTTP 请求、观察到的 WebSocket、配置缓存页数及异常。应用内部逐个定时器与订阅的全量计数需应用侧额外探针。
