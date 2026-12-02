# FEGA-03 设计 Token

颜色由 Renderer 的 tokens.css、dark.css 与 light.css 管理。Element Plus 官方 dark 类由现有主题模块同步，element-plus.css 将业务语义映射到全局控件。

| 用途 | Token |
| --- | --- |
| 外壳、导航、背景 | nc-bg-app、nc-bg-sidebar、nc-bg-header、nc-bg-page |
| 面板、弹层、终端 | nc-bg-panel、nc-bg-elevated、nc-bg-code |
| 边框与焦点 | nc-border、nc-border-light、nc-border-strong、nc-text-active |
| 内容文字 | nc-text-primary、nc-text-secondary、nc-text-tertiary、nc-text-disabled、nc-text-inverse |
| 交互 | nc-bg-hover、nc-bg-active、nc-table-selected-bg |
| 状态 | nc-success、nc-warning、nc-danger、nc-info 及 nc-status 对应背景 |
| 运行、等待、取消 | nc-status-running-bg、nc-status-pending-bg、nc-status-cancelled-bg |

运行用强调色，成功用绿色，警告用琥珀色，错误用红色。等待、停止及取消保留中性色。状态标签应提供可读文字。共享表格使用 nc-table 系列，弹窗、菜单、日期组件及提示框统一映射到 elevated 表面。图表继续通过既有主题事件读取 Token，终端沿用 code 表面和前景色。
