# Release 文档事实源与同步边界

本记录只说明 Release 相关文档的责任边界，不改变产品版本、构建号、发布状态、安装器或打包流程。

## 当前事实源

| 事实 | 当前来源 | 责任 | 同步方式 |
| --- | --- | --- | --- |
| 产品版本 | `src/netconsole/core/version.py` 的 `APP_VERSION` | 产品版本唯一事实源；当前候选为 `v1.5.26` | Python、Electron 和包元数据通过既有构建/运行契约消费；正式版本仅在发布门禁通过后显式步进 |
| 正式包功能门禁 | `docs/release/PACKAGED_FEATURE_MATRIX.md` | 说明正式 Electron 包的功能包含范围、Feature Gate 预期和验收状态 | 发布前人工审阅；本次仅把过时的 `v1.5.4` 标题修正为 `v1.5.5`，不改历史变更内容 |
| 项目级完整更新历史 | `docs/CHANGELOG.md` | 面向仓库、发布审阅和完整历史的详细变更记录 | 发布变更时人工维护；它不是当前 Python 包构建的直接 changelog 输入 |
| 包内精简更新日志 | `src/netconsole/docs/changelog.md` | 面向 About/包内展示的精简用户可见日志 | `scripts/build/sync_runtime_changelog.py` 从 canonical 日志生成，`clean_build_spec.py` 复制到 `netconsole/assets/changelog.md`；运行时优先读取包内 asset |

## 两份 changelog 的审计结论

两份文件包含相同版本的一部分用户可见事实，但结构、粒度和覆盖范围不同：根文档保留完整项目历史与分类，包内文档只保留适合随包展示的压缩摘要。因此它们属于 **B：不同责任**，不是应当直接拼接或要求字节级相同的 COPY/MIRROR 文件；差异较早版本的段落也属于各自责任范围内的历史内容，不应回填合并。

根文档是完整事实源，包内文档由 `scripts/build/sync_runtime_changelog.py` 生成精简内容；`tests/test_changelog_sync.py` 校验版本顺序、内容指纹和生成结果。两份日志仍按各自责任控制粒度，不要求历史内容字节级相同。

## 后续建议

后续若要降低同步风险，应先定义结构化 Release Note 的唯一输入，再由它生成完整历史索引和包内精简日志，或至少增加只读一致性检查，检查版本标题及必需用户可见事实。该建议不预判实现方式，也不在 Phase 1.5 修改现有打包/安装器契约。
