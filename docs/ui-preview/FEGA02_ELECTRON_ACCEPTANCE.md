# FEGA-02 Electron 实机验收

使用源码 Electron 43.1.1、现有 Main/Preload 和隔离 Python Backend。原生窗口由 Win32 设置，通过窗口尺寸和 Renderer 数据交叉核对。

| Windows 外框 | Renderer 内容区 | 左侧实际拖动 | 右侧实际拖动 |
| --- | --- | --- | --- |
| 1920×1080 | 1904×1041 | 200→252px | 320→356px |
| 2560×1440 | 2544×1401 | 232→284px | 384→420px |

每档均验证取消预览、键盘调整、边界、默认值、折叠、筛选、搜索、详情切换和刷新恢复。窗口改变后默认宽度随工作区变化。偏好通过既有白名单 UI Preference 保存，拖动期间只更新页面状态。单页禁用验证在两档原生窗口通过，多页跳转在浏览器与真实 Electron 用扩充的合成数据验证，第二页均为 7 条。极窄窗口、表格水平滚动完整矩阵和真实长时内存尚未完成。

原生证据为 Workspace `reports/tests/feega-device-management-pilot-02/native-electron-*.png` 和 `native-electron-layout.json`。以 electron 开头的双尺寸截图为另跑的模拟 viewport。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
```

浏览器和 Electron 各用 Workspace 标准隔离数据根。未执行真实设备连接、配置或制品发布。
