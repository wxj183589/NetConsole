# NetConsole 1.5.22 发布报告

版本来源：`APP_VERSION = v1.5.22`，本任务未重复提升版本号。

## 目标制品

| 制品 | 状态 | 路径 / Hash |
| --- | --- | --- |
| Windows Full 安装版 | PENDING | 完成正式构建后补录 |
| Windows Full Portable ZIP | PENDING | 完成正式构建后补录 |

## 验收矩阵

| 项目 | 状态 |
| --- | --- |
| 源码定向测试 | PASS |
| 全量门禁 | PARTIAL：Renderer、Electron、架构、Ruff、文档和主契约通过；Python 6153 passed / 3 skipped / 1 个本任务外 H3C 断言失败 |
| 包级 smoke | PENDING |
| Electron 双分辨率 | PASS：1920×1080、2560×1440 真实开发数据只读验收 |
| 全新 Windows 用户交互式安装 | NOT AVAILABLE，当前环境没有独立全新 Windows 用户会话 |
| 覆盖安装/升级/卸载人工流程 | NOT AVAILABLE，需独立安装态窗口验收 |
| 真实设备 | NOT RUN，禁止配置写入 |

构建成功不会自动提升为真实安装 PASS；未执行项保持 `PENDING / NOT AVAILABLE`。

## 数据安全

`PRODUCTION_DATA_MODIFIED=0`
`DATABASES_REMOVED=0`
