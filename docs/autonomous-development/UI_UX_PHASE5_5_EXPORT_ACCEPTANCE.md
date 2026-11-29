# Phase 5.5 原始导出

| 数据 | 定向验证 |
| --- | --- |
| Heartbeat | 复验原行字节还原及按 Run、MR、时间过滤。 |
| MESH | 在 256 行批次内复用同一个原始成员读取，保留导出顺序和精确行号。复验两个命中和一个缺失时成员只打开一次，缺失标记 `NOT AVAILABLE`。 |
| Quick Ping | 复用回放的 Run、站点、大小、摘要校验读取已登记 gzip 分段，保留解压后的原始行字节，拒绝遭篡改的文件。保留 JSON。 |

专项 51 项 Python 测试通过。Heartbeat JSON 在源码 Electron `3469e3e9` 通过 Windows 原生另存，解码后与夹具中的 1 条原始记录字节一致。文件为 Workspace `reports/tests/legacy-ui-ux-phase5-5/heartbeat-native.json`，SHA-256 为 `3B17F28852E94D07D8CBDA45B11DA2B70A5A8D7CD279C36D2D85A7EFE1BDEC55`。

MESH 和 Quick Ping 分别通过 Windows 原生另存为 `原始记录-MESH.json` 和 `原始记录-Quick-Ping.json`。每个文件包含 1 条可逐字节匹配隔离夹具的原始记录。两文件 SHA-256 分别为 `1479a5360081984487a2e3e31cb8208990f06e8525aef88665b12c4877e72302` 和 `fa9cfebcc0fc679261090695a799caf44cc9641b5424697eb9880cb450484960`。原生取消未生成文件，导出任务数未增加。

Heartbeat 同名覆盖提示通过。取消后测试文件 SHA-256 保持为 `AE5132F1BAA1C4FEDFBADE76F5D0813E25E0785E5A007DB242827A7B93D6D893`，没有生成任务。确认后生成 1 项完成任务，文件 SHA-256 更新为 `C1885733078EE3A9C13EB4C786A377229A42D3BEDECE8F9EE168CA28A00B5897`，原始记录字节一致。

合成分段归档使用真实 ZIP 成员。10 万条由 100 个成员提供，输出 119,078,383 字节，导出耗时 10.054 秒，进程峰值 199,045,120 字节。100 万条由 1,000 个成员提供，输出 1,194,430,786 字节，导出耗时 113.844 秒，进程峰值 201,891,840 字节。两轮均逐条核对顺序和原始载荷字节。计时只覆盖直接导出。证据和脚本位于 Workspace `test-data/NetConsole/phase55-mesh-scale-c0e4dde5`。更长载荷、成员分布不均及真实历史搜索仍待复验。
