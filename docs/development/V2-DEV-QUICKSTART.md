# NetConsole V2 开发快速开始

本页只描述当前 `nc-v2` 源码可复现的开发流程。它不代表 Windows 安装、真实设备或现场验收已经通过。

## 固定工具版本

- Windows 11
- CPython 3.13
- Node.js 24
- pnpm 11.19.0

CI 在 `engineering-hardening.yml` 中固定使用 pnpm 11.19.0。开始前确认：

```powershell
python --version
node --version
pnpm --version
```

若 pnpm 版本不是 11.19.0，先切换到该版本再安装锁定依赖。不要用未锁定的 `npm install` 替代 pnpm 安装。

## 初始化 Python 环境

从仓库根目录执行：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c constraints.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

## 安装两个前端工作区

两个工作区各自拥有 `pnpm-lock.yaml`，必须分别使用 frozen lockfile 安装：

```powershell
pnpm --dir apps\desktop_renderer install --frozen-lockfile
pnpm --dir apps\desktop_electron install --frozen-lockfile
```

## 启动 V2 Product

只在专用测试账户运行，避免连接真实用户数据根。已有数据目录异常时停止并保留现场，不删除、重建或回退旧库。

```powershell
cd apps\desktop_electron
pnpm dev:v2-product
```

V2 Product 使用 Electron `app.getPath('appData')` 下的 `NetConsole-V2-Operator` 数据根，并通过正式 Product 入口启动。启动成功不等于 Windows 安装态或真实设备验收通过。

## 定向验证

回到仓库根目录后，可按修改范围执行：

```powershell
cd ..\..
.\.venv\Scripts\python.exe -m pytest tests\test_v2_integer_foundation.py tests\test_v2_product_tasks_history_exact.py -q
pnpm --dir apps\desktop_renderer test
pnpm --dir apps\desktop_renderer build
pnpm --dir apps\desktop_electron test
pnpm --dir apps\desktop_electron run typecheck
pnpm --dir apps\desktop_electron run build:main
```

完整质量门禁：

```powershell
.\.venv\Scripts\python.exe -m scripts.quality.local_gate --mode auto
.\.venv\Scripts\python.exe -m scripts.quality.local_gate --mode full
```

`pytest`、Renderer/Electron 测试、类型检查和构建分别报告；任何未执行项都不能标记为 PASS。Linux 结果不能替代 Windows、安装包、真实设备或长稳验收。

## 常见问题

- `pytest`、`ruff` 或构建工具缺失：确认使用 `.venv\Scripts\python.exe`，并重新执行 requirements-dev 安装。
- pnpm lockfile 报错：确认两个工作区都使用 `--frozen-lockfile`，不要删除或手工改写 lockfile。
- Product 数据根异常：停止启动，保留目录、日志和 Raw，交由数据安全/Windows 验收负责人处理。
- 页面显示版本不一致：核对 Renderer、Backend 和 Electron Build ID；不要用源码版本字符串替代运行时身份。
- 真实设备、安装升级或 8/24/72 小时长稳：这些不是本地快速开始流程，必须按 Windows 验收包单独执行。

相关规范：

- [开发规则](../DEVELOPMENT_RULES.md)
- [测试基线](../testing/BASELINE.md)
- [构建与发布](../release/BUILD_AND_RELEASE.md)
- [V2 架构](../ARCHITECTURE.md)
