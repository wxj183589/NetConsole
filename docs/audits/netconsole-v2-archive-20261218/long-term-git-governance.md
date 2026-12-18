# Long-term Git governance rules

1. Keep `main`, `nc-v2`, formal release tags and open-PR heads protected by explicit retention rules.
2. Use one task branch/worktree per logical task; do not create parallel branches for retries.
3. Before deleting any branch or tag, snapshot SHA, PR/worktree state and object reachability.
4. Delete only explicit refs after a current SHA recheck; never use wildcards or force push.
5. Keep unmerged, unique-patch, open-PR and unverified refs until an owner or evidence closes them.
6. Keep product code, DevStatus, reports and release assets in their owning project boundary.
7. Keep backup bundles, remote ref snapshots and SHA-256 manifests before history cleanup.
8. Treat build/test/Mock evidence separately from real data, installation and field acceptance.
9. Retire task-generated files together with a branch/worktree only after checking processes, DB WAL/SHM, references and recoverability.
10. Never modify production data or the D:\study root repository as a shortcut for project governance.