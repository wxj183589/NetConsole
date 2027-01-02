# V2-B13 Shadow History transaction granularity

Two equivalent POSIX TEST strategies, 64 identical synthetic observations per run, 100 fresh independent temporary shadow databases per arm. Alternate arm order; bootstrap and semantic readback are outside the timing. Products have equal typed field tuples on all persisted observations (SHA-256 1cf6b456969026d09fa99cd214beb5f182b88b465c8caa4a76c008df912c7bd6). Chunk failure rolls back all earlier rows of the failed chunk, including a late identity conflict.

| Arm | Wall P50/P95/P99 ms | CPU P50/P95/P99 ms | Mean observations/s | Max closed shadow bytes |
| --- | --- | --- | ---: | ---: |
| One independent commit per row | 147.0928 / 188.0195 / 233.6078 | 68.2819 / 93.7768 / 145.0131 | 421.84 | 81,920 |
| One 64-observation commit | 3.1009 / 5.6383 / 6.7350 | 1.4242 / 2.0738 / 4.5033 | 18,727.69 | 81,920 |

Common single-process high-water RSS: 19,484 KiB (combines both paths). The batch code compares against a deliberately separate commit per row, not a claimed product-wide speedup. No network, official data, WAL behavior, lock wait quantiles or concurrent writers in this sample; the four-domain shadow currently uses DELETE/FULL and SQLite rollback journaling. Windows/Electron and actual cadence are not measured. Capacity: one call validates and commits at most 256 envelopes.

Reproduce from the product checkout with the prerequisites for shadow TEST documented in the source, using `PYTHONPATH=src python -m scripts.dev.v2_shadow_chunk_benchmark --rounds 100 --rows 64`.
