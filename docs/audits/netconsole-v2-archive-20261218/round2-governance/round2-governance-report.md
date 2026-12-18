# NetConsole 第二轮 Git 分支及标签治理报告

状态：GIT_GOVERNANCE_ROUND2_COMPLETE
生成时间：2026-12-18 19:00:20 +08:00

## 最终引用状态

- GitHub 远端分支：3 个（main=4d2b03bef19eaa476711da0f7b3634a4dbea523f；nc-v2=6702ed0108ba79dd49bbdb8925a60689d0461ee2；archive/netconsole-v2-documents=6ffd9fe11118d2bc558b47d730ad7bdf40ac0e78）
- 本地分支：main, nc-v2
- GitHub 远端标签：12 个；本地标签：12 个
- 保留标签：9 个正式版本标签 + 3 个 V2 阶段标签。
- WIP 标签：远端=False；本地=False；删除记录见 wip-tag-deletion.csv。
- 第二轮授权分支：28 个；最终远端缺失确认：28 个。

## 删除与恢复证据

- 第一轮恢复归档：D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-173457（分支 91 个、标签 29 个；SHA256SUMS 无 mismatch=True）。
- 第二轮 Bundle：local-all-round2.bundle；SHA-256=4E96B680D376C762E546C08F559E256EC43259079D5D75A8491F903FD7DE0E80；bundle verify 结果为 complete history。
- 第一轮 Bundle SHA-256=0CB350A9E9CB4FBE8FDECB6ABAA98614FF5884ABC851E2677B875023C772E5E3。
- 第二轮独立恢复库 restore-round2 工作树 clean；对象恢复摘要：first_round_branches=91; first_round_tags=29; round2_branches=28; round2_wip_tags=1; unrecoverable=0。
- fsck 仅有历史 largePathname 警告及删除引用后的 dangling 对象，无 missing objects；原始输出保留在 local-fsck.txt 与 restore-fsck.txt。
- 已关闭且未合并的 PR #141/#142 资料已归档到 archive/netconsole-v2-documents；未发现开放 PR 阻止本轮删除。

## V2 资产与边界

- nc-v2 仍为 6702ed0108ba79dd49bbdb8925a60689d0461ee2，指向 V2-C 云端收口 6702ed01；main 保持 4d2b03bef19eaa476711da0f7b3634a4dbea523f，未修改产品工作树。
- V2 阶段标签继续指向 997037d2、c2f3e0232b800285b0a0b67f759ddb5539fe5991、6702ed0108ba79dd49bbdb8925a60689d0461ee2。
- Codex 审计提交 46ac4b57 不在 nc-v2 产品主线；已留在归档证据中。
- b8ae8de9 未确认存在于当前可验证引用中，未虚构恢复引用。

## 可恢复路径

- 第二轮删除分支的精确 SHA、第一轮历史引用恢复矩阵、WIP 标签对象、Bundle 和独立恢复库均保留在本目录。
- 恢复步骤见 restore-instructions.md；分支/标签审计见 branch-audit-matrix.csv、tag-audit-matrix.csv 和 object-recovery-matrix.csv。

## 限定说明

- 本轮仅执行 Git 引用治理与研发资产归档；未修改产品源码、数据库、现场设备或安装包。
- 未执行产品测试、构建或安装验收，符合本任务边界。
