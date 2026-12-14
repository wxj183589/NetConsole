# Phase D0.1｜28 最终验收

最终状态：`PARTIAL`

## 已完成

1. 单张混合图改为连续数值、离散状态、事件三个 Track 类型。
2. 每条 Track 独立显示单位、当前值、统计、覆盖率和数据质量。
3. 四个 V2 Tab 按业务域提供各自指标分类和 Track picker。
4. 支持添加、搜索、隐藏、显示、删除和排序 Track。
5. 新增共享时间 Navigator、快速范围、自定义范围、历史/Live、回到最新、暂停/继续和 Overview 事件点。
6. 所有 Track 共享 viewport 和 selectedTime；缺口保持 null/空白。
7. 保留 D0 的四个 Adapter、结果契约、取消、缓存、事件关联和对账器。

## 未完成

- 未接入真实旧版数据、真实 Raw 或真实采集线程；
- 未启动真实 Electron 并生成 1920×1080、1600×900 截图；
- Live 模式当前是合成展示状态，不代表真实实时采集验收；
- 真实数据覆盖率、归档缺口、Raw 跳转和多 MR 实时队列仍待 D1 授权只读接入。

## 数据与 Git 安全

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
REAL_DATA_ACCESSED=false
SCHEMA_CHANGED=false
RAW_MODIFIED=false
COMMIT=NOT CREATED（按任务明确要求）
PUSH=NOT RUN（按任务明确要求）
```

当前工作树中的 Phase C/D0 既有 dirty 和未跟踪文件均保留，未执行清理、回滚、暂存、提交或推送。D0.1 只新增/修改 V2 展示层、交互状态、图表测试和 24–28 报告。

## 下一步

在用户明确授权的隔离数据环境中，为四个 Adapter 接入旧版只读查询，先完成真实数据新旧对账，再做 Electron 截图和性能验收；不提前替换旧入口或生产数据链。
