# Phase 5.8.8 ELECTRON ACCEPTANCE

源码 Electron 接入合成 TEST DataRoot 的回环 Telnet。1920×1080 与 2560×1440 通过 CDP 模拟。实测连接、终端菜单边缘、粘贴取消与编辑、服务端断开后重连及无重放。证据位于 Workspace `reports/tests/phase588/gui-final`。数据目录恢复另有合成开发根的源码 Electron 证据。

增量验收使用三个回环会话。临时分组创建、重命名、拖入、折叠、批量选中、移出和删除通过。1920×1080、2560×1440、1366×768 模拟视口均验证双终端容器位于同步工具栏与终端底栏之间。只有分组内的两条连接收到确认的粘贴，组外连接未收到输入。主动结束组外会话后，连接关闭且未发起首轮自动重连。证据位于 Workspace `reports/tests/phase588/gui-layout-verified/console.json`。
