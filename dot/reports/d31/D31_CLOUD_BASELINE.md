# D31: an isolated cloud regression route (2027-01-01, UTC+08)

**Base:** `d6042340c5e1164765ee2ff3b2db423ce50831e4` (nc-v2 independently confirmed).
A fresh single-branch checkout was created on the Dot cloud computer, with a separate Python 3.13.5 environment installed from this checkout's `pyproject.toml` and pytest. The checkout is separate from ROG and DSH worktrees. No production data or schema was used or changed.

`verify_cloud_recovery.sh /absolute/path/to/python3.13` refuses source/test changes and runs exactly the two existing AC batch recovery cases and two actual TCP/UDP loopback pressure/capacity cases. The latter check bounded pending groups, delayed drain recovery, original payload coverage, and capacity without asserting unexplained record loss. Durable storage is a test double. Actual cloud output:

```text
Python 3.13.5
.... [100%]
4 passed, 7 subtests passed in 2.75s
```

This restores an independent **portable** regression route. It is not approval of the Windows-specific layout gate, D197 product cases, FIT-AP first launch, or actual product persistence. It does not close the C202 recovery fix: the original unpublished patch is requested from its owner and remains unverified in this checkout. No field devices, GUI, or formal databases were accessed.

ROG should review the exact candidate after its original patch is available. No mainline push.
