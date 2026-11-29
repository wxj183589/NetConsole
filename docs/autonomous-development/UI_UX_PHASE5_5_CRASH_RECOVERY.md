# Phase 5.5 强制终止与数据对账

独立后端测试进程接收 20 条 UDP。分别在 Raw 落盘后、投影事务开始前，以及真实 SQLite 投影事务写入后、提交前调用 `os._exit`。事务中断后，两张投影表均无未提交行，`integrity_check` 通过。每个场景以新进程打开同一隔离库恢复，再执行一次回放。20 条 Raw 均对应唯一时间轴行，无重复。

Phase 5.4 隔离根最终有 40 个标记 `PARSED` 的注册 Syslog 文件，共 23,760 条 Raw。按文件和行号有 23,360 条匹配业务时间轴，其中 1,840 条 TCP 全部匹配，400 条 UDP 仅见于 Raw。WMESH 专项索引有 21,520 个唯一 Raw 引用。两个 spool 文件均为空。历史采样中的 760 条积压无法与最终差额逐条对应。

400 条未投影记录连续占据最终接收序号 23,361 至 23,760。它们是 20 个文件的第 12 至 31 行，均为有效 WMESH UDP 记录。源码中存在 Raw 写入线程和停机流程以文件末行推进 Parser 检查点的路径。现由 Parser 处理完成后按连续行号推进，内存与磁盘队列维持顺序，文件关闭保留已提交的解析游标。回归验证第 2 行失败后，即使第 3 行成功，文件仍停在 `PENDING_RECOVERY@1`。

源码 Electron `c0e4dde5` 在 Ground 正常采集期间强制终止了独立后端进程。重启同一隔离根后，同一 Run 的 Listener、Raw Writer 和 Parser 在 readiness 后第 0.56 秒尚未启动，第 5.09 秒均已自动恢复，第 30.10 秒仍在线。在第 25 秒补发 20 条 UDP，全部接收、落盘、解析和入库。前后合计 120 条 Raw 与 120 条唯一时间轴记录逐条一致，SQLite 完整性检查通过，Run 正常结束，所属进程及端口释放。另一轮恢复前已排空的 800 条 UDP 同样逐条吻合。

原始证据位于 Workspace `test-data/NetConsole/phase55-electron-backend-kill-observe30/summary.json` 及 `phase55-electron-backend-kill-raw/summary.json`。压缩期间、主进程和 Renderer 的强制退出仍需独立覆盖。
