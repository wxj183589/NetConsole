# Cloud V2 intake restore instructions

## 8.6

git clone --no-checkout source-recovery/b8ae8de9/NetConsole-8.6-b8ae8de9-完整冻结源码.bundle <recovery-dir>
git -C <recovery-dir> switch --detach b8ae8de960804b4803470a5e04c9ada31eda036c

## V2 complete base

git clone --no-checkout source-recovery/cee2bf7b/NetConsole-V2-cee2bf7b-complete.bundle <recovery-dir>
git -C <recovery-dir> switch --detach cee2bf7be8245d072820e315484ccf4733ab6c5e

## V2 cumulative increments

In the cee clone, fetch c72b7616 or 3e2f6c8e from their Bundle only after the complete base is present; each delta is not a standalone source archive.
c72b7616 and 3e2f6c8e are sibling branches from cee2bf7b. Do not merge them automatically.

## Missing checkpoint

14476e78 was not found in the received ZIP, nested checkpoints, Downloads, or recovered Git object databases. Obtain the original complete/delta Bundle before any nc-v2 update.

The local NetConsole main worktree and production data are not part of these restore commands.
