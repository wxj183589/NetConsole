# FEGA-02 设备管理验收

产品代码提交为 `a7ab8c78283f0c74992ef3672660fef78f198971`，基于 GitHub main `fbd89e85`。专项状态为 PARTIAL。

| 项目 | 结果 |
| --- | --- |
| 双面板拖动 | 两档原生窗口均实测。分组范围 176–288px，详情范围 300–440px。拖动预览、释放提交、Esc 取消、方向键和 Enter 重置已验证。 |
| 三档密度 | 标准模式基线 40px。两个原生窗口实测紧凑 34px、宽松 50px。窄表格区域中标准模式可随内容增高到 47px。 |
| 保存与恢复 | Windows Electron 刷新并重进设备管理后恢复宽度和密度，重新打开详情恢复右侧宽度。非法值解析及边界由定向单测覆盖。 |
| 业务回归 | 原生 Electron 双尺寸覆盖分组、筛选、搜索、详情切换和单页边界。浏览器与真实 Electron 均以 27 条合成数据验证 20 条每页及第二页 7 条。 |
| 性能 | 双尺寸鼠标拖动及键盘操作期间设备 API 请求增量为 0，页面异常为 0。未进行长时内存和渲染次数采样。 |

Renderer 定向 90 项、全量 1710 项通过。Electron 偏好定向 5 项及类型检查与 Main 构建通过。Python 设备与文档定向 146 项、Architecture 定向 24 项、Main Contract 12 项通过。Workspace Layout 和 Git Diff 通过。Full Gate 独立日志与结论见 Workspace 的 `reports/tests/feega-device-management-pilot-02`。

FEGA-01 原始截图、日志、Diff 和 ZIP 移入合规容器 `reports/tests/ui-live-preview`，原清单内 23 份证据已核对。原分支及报告继续作为基线。
