# Phase 5.8.7 双局点设备档案

- GitHub main 基线已包含 `f7e1a09e`。阶段工作补齐返回刷新、失败重试、局点切换取消和自动化验证。
- 设备管理与设备档案沿用实际分组查询和分组计数。设备管理仍负责分组写入，档案按 UUID 打开。返回档案列表恢复本局点的分组、查询和页码。
- 定向 Renderer 52 项和 Python 8 项通过。Ruff、脚本语法、Git Diff 通过。
- 同一源码 Electron 使用两个合成 SQLite 局点。A 局点验证默认全部设备、分组计数、管理 IP 搜索、服务端第二页、详情返回、移动后计数和 UUID。通过设置页在 A 的实际档案响应仍待返回时切换到 B，验证 B 数据未被旧响应覆盖。
- 同一次 Electron 运行对 B 完成默认列表、独立计数、跨局点 IP 排除、详情返回和分组移动，随后通过设置页恢复 A。A 的原始运行证据包含一次 B 空分组断言错误。B 的实际空分组为 0，修正脚本后 B 五项通过。

证据路径在 Workspace `reports/tests/phase587/archive/attempt-5/archive-both.json` 和 `reports/tests/phase587/archive/site-b/archive-b.json`。本次候选源码窗口的实际视口为 2560×1369。写入均为合成数据。
