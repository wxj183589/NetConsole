# Foundation exchange preview: V2-B10 initial slice

A host change is relative to an already accepted, compatible foundation revision. The caller supplies the expected site and authority independently of the incoming record. A local device identity must not be reassigned by incidental field equality or shared content hashes.

The preview currently handles an explicitly typed entity, proposed base revision and next revision, previous host base and current local state. A nonconflicting field can advance while local-only changes are preserved. If any field is concurrently edited differently, the entire entity remains unapplied pending review. Explicit null clears a field; absence is unchanged. A host tombstone retires an unchanged host-owned entity without deleting history. A local edit or independent device ownership blocks automatic retirement. A second identical preview remains deterministic and produces no side effects.

This is not a complete package receiver: it does not advance revisions or publish anything, and cannot use the sender's manifest as authority. B09/B10 must bind the complete preview to an independently pinned package receipt, check every entity before publication, maintain recovery and idempotent replay using the receipt, and keep raw observation transport separate.
