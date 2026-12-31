# D24 independent readback and publication boundary

- Source code baseline: 09ed2b29bce626da5a249059bfe5f73dd9ff9c53 (remote nc-v2 independently checked at 04:30 UTC+08).
- Actual native run: GPT-5.6 Luna / xhigh verified from run log. Final report emitted 03:44 UTC+08, both recorded runner and CLI PIDs no longer match; wrapper JSON is stale RUNNING and no exit code was captured. Outcome is PARTIAL, not claimed exit-zero.
- Independently recomputed private manifest: 23,458 distinct asset IDs, 12,243,625,186 bytes; 23,455 hashes, 3 SKIPPED_SENSITIVE_NAME, 594 duplicate hash groups, 0 recorded unstable files. 310 SQLite-header candidates; 158 read-only quick_check results all ok; 152 withheld for WAL/SHM. File metadata dates are not business-event dates.
- Important correction to historical report wording: original scanner checked 16-byte headers before sensitive-name exclusion; two of the three hash-skipped files were SQLite candidates whose schema/count/date-aggregate checks ran read-only. No such field values, raw paths, private manifest, raw data or detailed source hashes are published. The two are not D25 conversion candidates. The other 156 read-only SQLite checks plus 152 WAL/SHM candidates are not themselves Product verification.
- Local private manifest SHA-256: 749086b11b3ddc27fe5b61ed70f64242cc10ae864105797e96ccf315b37b2a25. This digest is an audit anchor only; private manifest not in Git.
- Reusable scanner copy is hardened for future use: mandatory new output under isolated VLAB evidence directory, disjoint input/output, no header or SQLite content access for sensitive-named files, quick_check non-ok not verified. These changes do not retroactively alter historical counts. No source rerun or production writes.
- D25 may prepare independent field mapping only using non-sensitive qualified evidence; WAL/SHM and unknown records remain unverified. No production migration, new schema or G2.

Hardened-copy synthetic isolated smoke: 5 assertions PASS (ordinary SQLite quick_check, sensitive-name file skipped before header/SQLite read, source hashes unchanged, reused output refused, source-nested output refused). Not Product verification.

Publication copies normalize CRLF to LF (original files retained untouched). Original local file SHA-256:
- D24_EXECUTIVE_SUMMARY.md: b5135cd1ab405313109c2cf9d48abcb53b4e646caad3f47e61d4ad254818b1c1
- D24_V1_ASSET_INVENTORY.md: f12caf1fdc74ca35340a23de3f545a57977b439bc6df92a6861a2bbc7c7150fb
- D24_CONVERSION_PREPARATION.md: 76f2f4d31f1d3142e4dd5a960d01fc0af081521c00ed1800edc242f4319dbf27
- D24_TASK_STATUS.json: 901823df0d024d738d840a8438bd594eb872bf78cfca8886dcf1eccc79d8e949
