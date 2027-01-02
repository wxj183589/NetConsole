# V2-C12 initial resource admission policy

Resource samples keep unavailable data distinct from zero: caller-normalized CPU, RSS, free disk, open connections, durable locator queue, raw acknowledgement latency, SQLite wait and observed durable write throughput are separate. Budgets are explicit and can later be configured per profile. Capture must not silently discard a received response.

Decision order: disk reserve crossed or unconfirmed write means stop new capture; maximum connections or queue depth or slow raw confirmation means hold new capture; softer CPU/RSS/disk or SQLite wait means defer nonessential analysis only; otherwise normal. Lowering background load never upgrades bytes to durable. Non-committed receipt and missing metrics are not OK evidence. This commit supplies policy and tests; OS probe and actual task UI wiring are separate.
