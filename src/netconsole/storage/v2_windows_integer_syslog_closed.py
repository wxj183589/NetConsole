"""Read-only proof of one independently pinned, closed Windows TEST Syslog pair."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import sqlite3

from netconsole.core.v2_integer_identity import require_id
from netconsole.storage.v2_integer_syslog_test_receipt import (
    _FACT_SQL,
    _MAX_COUNT,
    _MAX_SEGMENT,
    _RECEIPT_SQL,
    _SEGMENT_SQL,
    _review_receipt_chain,
    _valid_digest,
    _verified_facts,
)
from netconsole.storage.v2_windows_capture_probe import (
    WindowsCaptureProbe,
    _open_private_windows_test_closed_receipt_view,
)

_SCHEMA = {
    ("table", name, sql.replace(" IF NOT EXISTS", "", 1))
    for name, sql in (
        ("integer_syslog_segment", _SEGMENT_SQL),
        ("integer_syslog_receipt", _RECEIPT_SQL),
        ("integer_syslog_fact", _FACT_SQL),
    )
}


@dataclass(frozen=True, slots=True)
class ClosedWindowsIntegerSyslogPin:
    """From an independent approved witness, never inferred by the verifier."""

    raw: WindowsCaptureProbe
    receipt_index: WindowsCaptureProbe
    raw_sha256: str
    index_sha256: str
    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int
    count: int

    def __post_init__(self) -> None:
        for item in self._identity():
            require_id(item)
        if (
            type(self.raw) is not WindowsCaptureProbe
            or type(self.receipt_index) is not WindowsCaptureProbe
            or type(self.raw.volume) is not int or self.raw.volume <= 0
            or self.raw.volume != self.receipt_index.volume
            or self.raw.stream_id != self.receipt_index.stream_id
            or any(
                type(value) is not bytes or len(value) != 16 or not any(value)
                for value in (self.raw.stream_id, self.raw.leaf_id, self.receipt_index.leaf_id)
            )
            or len({self.raw.stream_id, self.raw.leaf_id, self.receipt_index.leaf_id}) != 3
            or not all(map(_valid_digest, (self.raw_sha256, self.index_sha256)))
            or type(self.count) is not int or not 1 <= self.count <= _MAX_COUNT
        ):
            raise ValueError("independent closed integer Syslog file and scope pins required")

    def _identity(self) -> tuple[int, int, int, int]:
        return self.site_id, self.run_id, self.session_id, self.raw_stream_id


@dataclass(frozen=True, slots=True)
class VerifiedWindowsIntegerSyslog:
    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int
    count: int
    raw_sha256: str
    index_sha256: str


def _verify_closed_contents(raw: bytes, index: sqlite3.Connection, pin: ClosedWindowsIntegerSyslogPin) -> None:
    if not 0 < len(raw) <= _MAX_SEGMENT:
        raise ValueError("closed integer Syslog Raw outside approved bounds")
    objects = index.execute("SELECT type,name,sql FROM sqlite_schema LIMIT 4").fetchall()
    if len(objects) != len(_SCHEMA) or set(objects) != _SCHEMA:
        raise ValueError("closed integer Syslog schema mismatch")
    identities = index.execute(
        "SELECT id,site_id,run_id,session_id,raw_stream_id FROM integer_syslog_segment LIMIT 2"
    ).fetchall()
    if identities != [(1, *pin._identity())]:
        raise ValueError("closed integer Syslog scope mismatch")
    with BytesIO(raw) as snapshot:
        count, _ = _review_receipt_chain(snapshot, index, pin._identity(), len(raw))
        if count != pin.count:
            raise ValueError("closed integer Syslog receipt count mismatch")
        # The shared verifier checks every Fact against the exact committed Raw.
        # Verification returns no payloads or mutable/writable handles.
        if sum(1 for _ in _verified_facts(snapshot, index, pin._identity(), count)) != count:
            raise ValueError("closed integer Syslog Facts count mismatch")


def verify_closed_windows_integer_syslog(root: Path, scope: str, pin: ClosedWindowsIntegerSyslogPin) -> VerifiedWindowsIntegerSyslog:
    """Reject live owners, replacements, sidecars, and incomplete evidence."""
    if type(pin) is not ClosedWindowsIntegerSyslogPin:
        raise ValueError("explicit independent closed integer Syslog pin required")
    expected = pin.raw_sha256, pin.index_sha256
    with _open_private_windows_test_closed_receipt_view(
        root, scope, syslog_identity=(pin.raw, pin.receipt_index), expected_sha256=expected,
    ) as (raw, index, digests):
        if digests != expected:
            raise ValueError("closed integer Syslog pair digest mismatch")
        _verify_closed_contents(raw, index, pin)
    return VerifiedWindowsIntegerSyslog(*pin._identity(), pin.count, *expected)
