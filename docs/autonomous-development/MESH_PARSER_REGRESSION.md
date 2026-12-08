# MESH 原始日志解析回归

## 1.5.24 本轮定向回归

`test_mesh_log_analysis.py` 和 `test_ac_mesh_link_resident_polling.py` 通过，覆盖日志分析与 AC 驻留轮询路径。原 15,002 条压缩日志比较仍使用下方历史证据。现场双 AC 切换和长稳为 `NOT VERIFIED`。

宁波 1 号线列车 41 的 2026_08_06_3meshlog.log.gz 来自隔离候选。压缩原件 SHA-256 为 0d890dac9c0cbca63a9c67ebfa4289306afb979076d721d9977bfb2ed96a5355。旧版 8ba3edc3 与当前版分别使用 parse_mesh_log_file 直接读取相同原件。

| 输出 | 1.5.23 | 当前版 |
| --- | ---: | ---: |
| 解析记录 | 15,002 | 15,002 |
| 解析提示 | 721 | 721 |

全部记录与提示的序列化 SHA-256 均为 10b62bf4c20d9fa551433060ce61272468c9a6e2dd1ba65ddfcf811f8792b8df。比较包含原始顺序、Radio、对端、时间和解析出的成对指标。721 条提示按原有解析语义保留。三行 Active/Standby 输入另做独立比对。回放工具位于 Workspace/test-data/NetConsole/v124-parser-baseline-8ba3edc3/mesh.py。

test_mesh_log_analysis 的计数器重置、负增量保护、采样容差、主备切换、成对指标和窗口回归已通过。AC 的刷新任务与驻留轮询单独运行定向测试。现场双 AC 切换和长时间运行仍待核验。
