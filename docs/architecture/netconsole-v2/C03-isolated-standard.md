# C03 · Ground STANDARD 隔离产品预览

原有 Ground `POST /start` 的传统行为不变。无正文、`{"mode":"STANDARD"}` 或显式 `isolated_v2:false` 保持传统语义；禁用现场采集的 TEST 进程仍拒绝传统启动。只有显式 `{"mode":"STANDARD","expected_site_id":"<当前局点>","isolated_v2":true}` 可进入已登记的隔离样本；设错站点、字符串布尔值或在其他模式携带旗标均拒绝。已登记且可用时，`GET /execution-modes` 单列 `isolated_standard_available:true`；原 STANDARD 一行仍报告传统路径可用性，不把预览伪装成现场功能。

应用本地注入 `GroundV2Wiring.standard` 返回 `StandardPorts`。只接受已就绪的 TEST Raw sink、最多 16 条不可变合成输入（每条最大 256 KiB、同一个明确地址角色），及独立解析、完成回执、投影和故障接口。此入口没有采集 socket、命令、物理目标或任意路径参数，不由 HTTP 配置数据位置。输入顺序、格式、摘要及解析版本写入独立身份描述。调用者为每一次全新合成采集选择独立流/代次；相同代次不能覆盖已确认的观测。

HTTP 入口执行 C01 STANDARD，先保存逐条回执，再交给 C11 有界异步 worker。队中不携带正文，worker 从正式的隔离 FileReceiptSink 重读并复核上下文和 SHA-256，之后才调用声明版本的解析器及持久幂等投影。接收、持久化、解析、投影分别报告实际数量；失败不撤销已确认的 Raw。单进程最多一个 STANDARD 预览，同一请求设有限等待时间，超时只报告实际已达到的阶段；未退出的 worker 会阻止下一次预览，不宣称任务完成。此短预览不产生 managed run ID，不改隔离任务注册表或封段导出。已验证真实 FastAPI 产品入口使用合成输入、真实既有 fping 解析器和 TEST Shadow 投影；这不等于默认 STANDARD 已全面切换到 V2。
