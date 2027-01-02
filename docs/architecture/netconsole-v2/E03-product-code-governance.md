# E03｜MESH 真实业务路径的代码精简

**结论：本次生产源码净减 79 行，整体 50% 目标未达。** 以用户指定原始产品基线为分母，不把本次局部减少、测试行数、交付包体积或文件压缩率当成整体达标。此项没有改变计算策略，不报告加速倍数。

| 同一口径的已提交树 | 文件 | 物理行 | 相对产品基线 |
|---|---:|---:|---:|
| 原始产品 997037d2 | 1,212 | 475,710 | 0 |
| 本片段父提交 589c424f | 1,257 | 487,388 | +11,678 |
| E03 代码 792f37ff | 1,257 | 487,309 | +11,599（+2.44%） |

50% 目标上限为 **237,855 行**。距该目标准线尚多 249,454 行，不能依据当前重复量断言可安全达成。并行分支和后续提交不会自动算入此版本数字。

## 重现实测范围

在仓库根运行：

```sh
python scripts/quality/measure_v2_product_lines.py 997037d2 792f37ff
```

同名 JSON 文件给出完整 SHA、按语言分组的文件数及行数。脚本只读两棵提交树，不修改或检出它们。按独立路径统计手写产品源码，含 main.py、Python 包、Electron 主进程/preload/原生启动器、Vue Renderer 与 index.html。空行与注释计入；未以换行结尾的最后一行计入。排除测试/夹具、第三方依赖、生成物、构建目录、脚本、资源与文档；包内 tools 仅计入导出 worker 入口和包标记。core/test_storage.py 虽以 test 命名，但产品 V2 持久化路径实际调用它，因此纳入。产品包内的模式开关、兼容路径、迁移和回退实现照计，即使尚未默认启用。此为明确可复核的产品源码口径，不是动态可达性证明，也不是整个仓库总行数。

## 修改与独立验证

- `mesh_report_process` → `MeshAnalysisReportService.build_report` → 报告行转换及 `build_quality_report` → `normalize_samples`；`export_worker` → `export_mesh_link_details_xlsx` → 明细导出及统计。三份旧 `_json_dict` 的参数、逻辑、异常处理一致；四个调用点统一使用模型层 `mesh_metric_mapping`。原始 dict（包括空 dict）保留实例，非对象或格式错误按原规则处理，0 与缺失不合并。没有新增缓存或改变解析时机。
- 移除 `mesh_link_detail_export` 导入时尚未被读取就被覆盖的旧 `LINK_DETAIL_COLUMNS` 元组；保留原公有名称、注解及对完整 54 列输出契约的别名。综合分析报告实际读取的 46 列 `ACTIVE_BUILD_ORDER_COLUMNS` 是另一契约，**未删除**。
- 修改前后对同一组 12 种输入比对四个调用点的明细数据、汇总、质量和报告输出，完整规范化 JSON 的 SHA-256 均为 `ae576ab9edc64eaab3d54595c7dd3497a99413189625625a024b67d96aa8b6a6`。公共 54 列、46 列名称及顺序的 JSON 指纹分别为 `90957a8bf216cd971ef5f46ed0e688b69607ffcbc91119eaaae458e1ee10b30a`、`14666cb66ce45283fb5b3e5ffc85f5d9fb9791ccb86fa1ee3177d4487b71cc8a`，修改前后相同。
- 六个定向文件 `test_v2e_product_line_measurement`、`test_v2e_mesh_metric_mapping`、`test_mesh_analysis_report`、`test_mesh_business_statistics`、`test_export_identity_diagnostics`、`test_mesh_web_contract`：112 passed（既有 Starlette 常量弃用提醒 1 条）。变更 Python 文件 Ruff 与 git diff 空白检查通过。不冒充原生 Windows/Electron/WPS 或现场验收。

下一步应寻找有真实入口、重复维护成本大的模块，先核实契约和所有调用者，再决定合并；不要把独立冻结回放比对器或实际在用的字段表当“重复代码”删除。
