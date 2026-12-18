# D24 · 轨旁 AP 查询的切站生命周期（T08 子项）

## 查到的问题

- 实际入口：局点管理 → `coordinateSiteSwitch` → `POST /api/v1/sites/{site_id}/activate/preflight` + `POST /api/v1/sites/{site_id}/activate` → `SiteApplicationService.switch_site` / Backend 就地重绑定。切站仍遵循现有活动任务门禁，不强制结束任务。
- 轨旁 AP 表格和上线总览此前主要通过请求代次忽略部分迟返，但两个读请求没有可释放的传输取消。同一保活页面预切时提前使用目标局点、未清空选择与关联任务；切换取消或失败后的实际局点可能仍是原局点。旧请求也可能在 Backend 已切换时读取了非预期局点。

## 修复边界

- 实际页面在预切、组件失活/卸载时 Abort 表格和上线统计请求；列表刷新还会替换本页同类旧请求。使用已提交的局点或重新询问 Backend，不以准备切到的目标作权威。保留代次护栏，即使传输模拟不守 Abort，旧 A 响应也不会盖掉切回后的新 A。切站清表格选择、详情和旧任务绑定；对已提交的任务不撤销，前端不将晚返任务回执挂到新局点，也不会把旧更新继续串到新局点的云文档同步。活动任务条目限定为当前轨旁页局点。
- `/rows` 与 `/plan/online-status` 新增可选 `expected_site`，新页面传该值；Backend 在开始读前核对，完成后再看当前局点是否仍与读时固定局点相同。跨站不匹配返回 `409 TRACKSIDE_AP_SITE_CHANGED`，旧无钉住调用方式保留。前端即使漏收另一窗口的切站通知，也会在 409 后清空旧视图，允许重新请求。Backend 不猜测同名设备、不改变查询库选择或光衰/在线的业务计算。
- Abort 是浏览器读取的取消，不是后台任务取消、也不是对已运行的 SQLite 调用做强杀；迟返仍通过 HTTP 钉住及渲染器代次防污染。Backend 的钉住识别不同活动局点，A→B→A 的同名迟返隔离由渲染器代次保证，不宣称增加了后端全局事务/网关世代。

## 验证

- 真实桌面会话 HTTP + 两套隔离 TEST SQLite，复用同一个合成交换机 UUID、IP 和接口，但不同局点分别保存业务标签。真实预检/热切 B→A→B→A；当前读可恢复且没有混站。放行故意滞留的旧 A HTTP 回包后得 409；在 B 时给 rows / online-status 传 A 也被拒，错误请求未进 rows 仓库。
- 四次真实 Ground 代次退役：旧 Quick Ping close 被调用，合成占用的 config worker 线程退出，旧 config/AC/ARP executor 不再接任务；新代次 Ground status 对应正确局点。禁用实际采集：没有启动 Heartbeat/Syslog 网络工作或诊断设备进程；Linux 只隔离未用到的 Windows iperf 定位，未模拟切站服务、授权、业务查询或数据库。
- 挂载实际轨旁 Vue 并走真实切站协调器（HTTP 响应模拟）：A→B→A，同键数据不串站，故意忽略取消的迟返模拟下旧 A/B 响应不覆盖新 A；失败切站恢复当前 A，遗漏跨窗口事件收到 409 会清旧表，卸载会取消尚在途读。独立 Fetch 测试核对 URL 钉住并验证底层信号确实 Abort。
- 未覆盖全部 T08、真实并行现场任务收口、全局各模块与站点切换压力/资源指标、Windows/Electron 安装态或现场设备。
