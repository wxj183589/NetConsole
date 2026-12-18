# Deletion log reconciliation

The initial deletion commands ran in several explicit-ref batches. Intermediate per-batch logs were overwritten by the final reconciliation. This final list is reconstructed from the immutable initial audit matrices and the final remote ref state: every candidate was present in the initial snapshot and absent in the final snapshot.

Branches reconstructed as deleted: 91
Branches still remote: 0
Tags reconstructed as deleted: 29
Tags still remote: 0
