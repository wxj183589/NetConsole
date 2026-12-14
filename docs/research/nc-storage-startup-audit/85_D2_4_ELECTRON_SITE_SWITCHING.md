# D2.4｜Electron 同进程站点切换

状态：`BLOCKED / NOT VERIFIED`。

本轮三局点均使用独立真实 Electron 只读实例，验证了每个实例的 Site 数据身份和 API 结果，但没有对真实数据根执行同一进程 A→B→A 激活。当前激活流程依赖持久化存储和站点初始化；在业务只读模式下强行调用会越过数据安全边界，不能作为验收手段。

已确认的保护条件：

- Site Registry 的稳定 ID 与物理目录名可解析到同一站点；宁波12使用 `legacy-dfd356e96ea0`，不是模糊比较中文目录名。
- Link/Identity/History 缓存含 Site 或活动源身份；History V2 路由按活动 Site 选择归档。
- 本轮没有发现跨局点缓存污染证据，但真实 A→B→A 取消旧请求、缓存命中和长时状态仍是 `NOT VERIFIED`。

下一步需要独立只读切换 harness，或用户授权的隔离开发 Authority；不得通过清空公共缓存掩盖隔离缺陷。
