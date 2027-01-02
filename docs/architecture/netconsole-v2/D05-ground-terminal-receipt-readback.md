# D05｜现有 Ground 任务终态回读（恢复版）

在现有 FastAPI GET /api/rail-transit/ground-unattended/execution-runs/{run_id} 为明确注册的 TEST 局点和已确认任务提供只读回读。采用 C 阶段 GroundRunRegistry 的原本持久生命周期账本，不是 B 阶段通用 SQLite 批次回执迁移；不从批次摘要推断任务状态或计数。

受信任的 C writer 通过 `pin_terminal` 确认已退出执行位的终态、账本文件、锁和 SHA-256，并完成已有的目录同步职责。停止 writer 后，将这个本机专用的局点 UUID、产品局点、模式、任务号和目录/锁/文件身份交接给 `GroundTerminalRunReader`，在现有 TEST 工厂注入 `ground_v2_terminal_reader`。必须与隔离 V2 repository UUID 和活动 TEST 根匹配，禁用传统采集和生产写，不能同进程接入 runner。撤去该注入即可回滚。没有新增路径、DTO、GUI 找回界面、现场数据或 Windows 验收。

读取只打开已存在的锁和账本，用非阻塞共享锁，从同一描述符验证 SHA，并检查私有文件及身份。错任务或模式 404；错局点、错误运行时、无法核验、暂存不完整、文件被原字节替换、链接等均停在原业务错误边界，不回退或修复。中断未确认终态不显示为成功；仅在独立显式 C 恢复后才读已确认 FAILED，进度保留 null。GET 不创建、不修改、不执行 fsync、不重启任务。现有 DTO 保持一致，只授予所登记模式 can_status，无 start 或 stop。
