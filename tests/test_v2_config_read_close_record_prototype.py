"""TEST-ONLY close-record contract prototype; NOT a production recovery protocol.

Parsing proves consistency, never origin authenticity or transport exit. No writer,
production consumer, task settlement, lease release, or durable close authority is
introduced. Even a valid record remains an untrusted claim after a process hop.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest


@dataclass(frozen=True)
class _UntrustedCloseClaim:
    canonical: bytes
    # Intentionally no authorized/closed/drained flag or task mutation method.


_IDS = ("site", "task", "session", "source", "generation", "device", "address")
_FILES = ("root_file", "tasks_file", "history_file", "raw_directory", "raw_file", "receipt_file")
_SCOPE = (*_IDS, *_FILES, "operation", "launch", "scope_sha256")
_FIELDS = {*_SCOPE, "kind", "version", "outcome", "observed_ns", "recorded_ns", "expires_ns", "receipt_sha256"}


def _canonical(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _decode_claim(raw, *, expected, now_ns):
    """Validate syntax and exact scope ONLY; caller still lacks exit authority."""
    if type(raw) is not bytes or not 0 < len(raw) <= 8192:
        raise ValueError("bounded record required")
    try:
        record = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("invalid record") from exc
    if type(record) is not dict or record.keys() != _FIELDS or _canonical(record) != raw:
        raise ValueError("exact canonical record required")
    if record["kind"] != "config-read-close-claim-prototype" or type(record["version"]) is not int or record["version"] != 1:
        raise ValueError("unsupported record version")
    if type(expected) is not dict or expected.keys() != set(_SCOPE):
        raise ValueError("independent exact scope required")
    for field in _IDS:
        if type(record[field]) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", record[field]) is None or int(record[field]) > 2**63 - 1:
            raise ValueError("positive exact identity required")
    for field in (*_FILES, "launch"):
        if type(record[field]) is not str or re.fullmatch(r"[0-9a-f]{32}", record[field]) is None or record[field] == "0" * 32:
            raise ValueError("exact file or launch identity required")
    if len({record[field] for field in _FILES}) != len(_FILES):
        raise ValueError("aliased evidence rejected")
    for field in ("scope_sha256", "receipt_sha256"):
        if type(record[field]) is not str or re.fullmatch(r"[0-9a-f]{64}", record[field]) is None:
            raise ValueError("exact digest required")
    if (type(record["operation"]) is not str or type(record["outcome"]) is not str
            or record["operation"] not in {"CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"}
            or record["outcome"] not in {"FAILED", "CANCELLED", "RAW_ONLY"}):
        raise ValueError("no reconstructed success allowed")
    if any(type(record[field]) is not int for field in ("observed_ns", "recorded_ns", "expires_ns")) or type(now_ns) is not int:
        raise ValueError("integer clock required")
    if not 0 < record["observed_ns"] <= record["recorded_ns"] <= now_ns < record["expires_ns"] <= record["recorded_ns"] + 900_000_000_000:
        raise ValueError("expired or invalid clock")
    if any(type(expected[field]) is not str or record[field] != expected[field] for field in _SCOPE):
        raise ValueError("scope differs")
    return _UntrustedCloseClaim(raw)


def _record(operation="CONFIG_SNAPSHOT"):
    return dict(zip(_IDS, map(str, range(1, 8)), strict=True)) | dict(
        zip(_FILES, (f"{value:032x}" for value in range(11, 17)), strict=True),
    ) | {"operation": operation, "launch": "a" * 32, "scope_sha256": "b" * 64,
         "kind": "config-read-close-claim-prototype", "version": 1,
         "outcome": "RAW_ONLY", "observed_ns": 100, "recorded_ns": 200,
         "expires_ns": 400, "receipt_sha256": "c" * 64}


@pytest.mark.parametrize("operation", ["CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"])
def test_claim_survives_two_isolated_process_reads_without_becoming_authority(tmp_path, operation):
    assert os.environ["NETCONSOLE_RUNTIME_MODE"] == "test"
    record = _record(operation)
    raw = _canonical(record)
    path = tmp_path / "untrusted-close-claim.json"
    path.write_bytes(raw)
    scope = {key: record[key] for key in _SCOPE}
    # Child imports only this test prototype, not a production recovery API.
    script = """
import json, os, runpy, sys
from pathlib import Path
assert os.environ['NETCONSOLE_RUNTIME_MODE'] == 'test'
m = runpy.run_path(sys.argv[1])
raw = Path(sys.argv[2]).read_bytes()
claim = m['_decode_claim'](raw, expected=json.loads(sys.argv[3]), now_ns=300)
assert not hasattr(claim, 'authorized') and not hasattr(claim, 'closed')
assert not hasattr(claim, 'drained')
sys.stdout.buffer.write(claim.canonical)
"""
    before = path.read_bytes()
    for _ in range(2):
        result = subprocess.run([sys.executable, "-B", "-c", script, str(Path(__file__).resolve()), str(path), json.dumps(scope)],
                                capture_output=True, timeout=30, check=False)
        assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
        assert result.stdout == raw
        assert path.read_bytes() == before


@pytest.mark.parametrize("mutation", [
    {"version": True}, {"version": 2}, {"task": "01"}, {"site": "2"},
    {"session": "3x"}, {"source": "99"}, {"generation": "99"}, {"launch": "d" * 32},
    {"device": "99"}, {"address": "99"}, {"operation": "CONFIG_SAVE_FORCE"},
    {"scope_sha256": "e" * 64}, {"raw_file": "f" * 32}, {"tasks_file": "f" * 32},
    {"outcome": "OBSERVED"}, {"observed_ns": True}, {"recorded_ns": 301},
    {"expires_ns": 300}, {"expires_ns": 900_000_000_201}, {"closed": True},
    {"pid": 123}, {"receipt_sha256": "INVALID"}, {"operation": []}, {"outcome": []},
    {"root_file": "f" * 32}, {"history_file": "f" * 32},
    {"raw_directory": "f" * 32}, {"receipt_file": "f" * 32},
    {"receipt_file": f"{15:032x}"},
])
def test_malformed_expired_wrong_scope_or_self_asserted_exit_is_rejected(mutation):
    record = _record()
    scope = {key: record[key] for key in _SCOPE}
    with pytest.raises(ValueError):
        _decode_claim(_canonical(record | mutation), expected=scope, now_ns=300)


@pytest.mark.parametrize("raw", [b"", b"{}", b"null", b"x" * 8193, b"\xff", b'{"version":1,"version":1}'])
def test_missing_or_unbounded_claim_is_rejected(raw):
    record = _record()
    with pytest.raises(ValueError):
        _decode_claim(raw, expected={key: record[key] for key in _SCOPE}, now_ns=300)


def test_valid_claim_and_pid_cannot_confirm_owner_exit():
    record = _record()
    claim = _decode_claim(_canonical(record), expected={key: record[key] for key in _SCOPE}, now_ns=300)
    assert type(claim) is _UntrustedCloseClaim
    assert set(claim.__dataclass_fields__) == {"canonical"}
    # No authority token exists in this prototype. A later production consumer
    # MUST separately establish exact native exit under trusted pinned scope.
    assert not callable(claim)
