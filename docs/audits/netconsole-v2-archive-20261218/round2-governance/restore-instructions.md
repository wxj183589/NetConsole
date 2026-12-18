# Round2 restore instructions

Round2 bundle: D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-183729-round2\local-all-round2.bundle
Round1 bundle: D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-173457\local-all.bundle

## Restore a retired branch

Use the exact SHA from branch-audit-matrix.csv in an isolated clone:

```powershell
git clone --no-checkout <bundle> <recovery-dir>
git -C <recovery-dir> branch recovery/<task-id> <sha>
git -C <recovery-dir switch recovery/<task-id>
```

Do not recreate the old remote branch name automatically. Confirm owner, PR state and current refs before any future push.

## Restore a retired tag

Use the original tag object SHA and peeled target from tag-audit-matrix.csv. For annotated tags, recover the tag object first and never move a formal tag.

## Round1 recovery

The first-round 91 branch and 29 tag objects were checked against the first independent restore clone; round1-verification.txt records the SHA manifest result.