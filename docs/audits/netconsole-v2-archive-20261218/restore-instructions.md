# Restore instructions

The archive is a recovery aid, not a license to overwrite current work. First preserve the current state and compare the target SHA.

## Restore an old branch as a new local branch

```powershell
git clone D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-173457\local-all.bundle D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-173457\recovery
git -C D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-173457\recovery show-ref
git -C D:\study\NetConsole-Workspace\archives\git-governance\20261218\20261218-173457\recovery branch recovery/<name> <sha>
```

## Restore a deleted remote branch safely

1. Confirm the intended SHA in branch-audit-matrix.csv and branches-deleted.csv.
2. Confirm no current branch, open PR or protected ref would be overwritten.
3. Create a new local branch from the SHA in an isolated recovery clone.
4. Push a new explicit branch name, for example `recovery/<task-id>`; do not recreate the old name automatically.

## Restore a deleted tag

Use the object SHA from tag-audit-matrix.csv. For annotated tags, restore the original tag object only after checking its target and message; otherwise create a clearly named recovery tag. Do not force-update a formal tag.

## Remote snapshot limitation

The direct remote mirror attempt was incomplete. Do not treat github-mirror.git as a complete mirror. Use local-all.bundle plus github-heads.tsv/github-tags.tsv and the independent restore clone to recover the audited objects.