# D2.4｜三局点真实性能对比

测试方式：三套独立 Electron 只读实例，真实数据根 `D:\NetConsoleData.pre-1.5.24-20261209`，每项为直接 API 首次或代表性调用；不是合成数据，也不是同进程切换结果。

| 局点 | 规模/样本 | AC APS | 当前 Link | MR | Ground Heartbeat |
| --- | --- | ---: | ---: | ---: | ---: |
| hzdt-09 | 小；3 个 Ground runs | 189 / 100 ms | 51 / 153 ms | 41 / 33 ms | 10 MR / 411 ms（第二次 181 ms） |
| 宁波地铁12号线（`legacy-dfd356e96ea0`） | 中；1 个 Ground run | 994 / 334 ms | 48 / 135 ms | 36 / 59 ms | 18 trains / 339 ms |
| hzl10 | 大；11,270,819 ping samples | 948 / 356 ms | 266 / 470 ms 冷读；约 328 ms warm | 67 / 334 ms | 42 MR / 101 ms（优化后） |

格式为“数量 / 代表性 API 毫秒”。小局点 Heartbeat 受首次进程和数据批次影响，保留两次观测，不取最有利值伪造统一 P50。

## 判读

- HZL10 仍是绝对数据量最大、Link/历史范围瓶颈最明显的局点。
- 宁波12的 AC APS 数量较多，但当前 Link 数很小，不能用 Link 页耗时推断 HZL10 结果。
- hzdt-09 模块完整性和 Ground runs 与 HZL10 不同；缺失模块应显示无数据，而不是补零或继承其他 Site。
- 三局点 API 结果支持公共查询层的作用域和字段兼容；长时 Renderer/FPS 仍未测。
