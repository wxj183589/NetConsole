# 设备档案验收

2026-11-30，REAL_LAB_VM / INTEGRATION_TEST。三台设备均通过正式配置采集 API、独立 Worker、同设备快照查询、差异任务、ZIP 导出和 Artifact 下载。隔离局点为 `phase582-lab`。设备档案页面本轮的逐设备人工操作待验收。

| 设备 | 采集任务 | running / saved 快照 ID | 字节数 | diff 大小 | 导出 ZIP |
| --- | --- | --- | --- | --- | --- |
| AC | `config-web-eea715383ddf4548bb9fb4c13e889cc4` | 1 / 2 | 4976 / 4976 | 0 | 2851 字节 |
| SW | `config-web-081c9c929100480db1d01ea38d25318b` | 4 / 5 | 6876 / 6876 | 0 | 2933 字节 |
| FIT-AP | `config-web-dc0d6aca608b41d880494c64ba543c16` | 7 / 8 | 2719 / 2709 | 152 字节 | 2603 字节 |

AC、SW 的 running 和 saved SHA-256 分别相同。FIT-AP 两份配置存在真实差异。每份 ZIP 均包含 3 个成员，下载后二进制 CRC 检查通过。每组结果保留相同设备 UUID、采集时间、快照 ID 和内容哈希。通过 `/api/config-collection/actions` 采集，通过 `/diff/snapshots` 选择两个具体版本，通过 `/exports/snapshots` 生成导出。见隔离根 `test-data/NetConsole/phase582-real-lab/archive.json` 的三组记录。

本次仅执行配置读取。下发配置的前后状态核对独立验收。设备机密配置原文与 ZIP 仅保存在本机隔离测试根。
