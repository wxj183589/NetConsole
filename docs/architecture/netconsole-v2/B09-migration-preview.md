# V2-B09 migration fingerprint preview

This initial preview calls a registered immutable legacy snapshot gateway. It does not open databases, migrate records, read a live source or promote output. Rejects writable handles, unapproved identifiers, absent fields, ambiguous/duplicate stable keys, unsupported values or sizes. Digest output contains table, projected field names, count, exact table-DDL SHA, and an ordered business-field SHA with explicit NULL / integer / float / byte / text types.

The current table-DDL fingerprint does not yet include indexes/triggers or the whole database. Result streaming bounds client output, not the database execution working set or cost of sorting: use an indexed ordering plan and measure SQL, disk and lock impact before accepting larger migrations. The current gateway validates closed, immutable no-sidecar inputs; production and data-root use remain disabled.

Remaining: bind the snapshot digest and externally expected site/authority; reconcile selected source fields with a shadow destination one table at a time under the batch recovery journal; validate full schema and foreign-key/integrity evidence; compare every required business field; add dry-run/conflict summary, immutable manifest, atomic pointer publication under a recoverable switch and old-reader fallback. Do not overwrite legacy sources.
