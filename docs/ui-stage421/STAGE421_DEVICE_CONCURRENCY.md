# DEVICE CONCURRENCY

任务提交沿用 Job Center 在局点任务库中的设备资源锁。写入阶段另持有设备级文件锁，进程退出释放系统锁。不同设备沿用 Worker 的配置化并发上限。当前许可范围内只有一台已确认 S6850，真实多交换机并发为 NOT AVAILABLE。
