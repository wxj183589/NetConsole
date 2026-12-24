"""Verify the formal pair primitive's ordering and fail-closed behavior."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair

_RAW_ID = b"r" * 16
_RECEIPT_ID = b"i" * 16


class PairDriver:
    def __init__(self):
        self.contents = {"1.raw": b"", "1.receipt": b""}
        self.open_handles = set()
        self.events = []
        self.raw_readback_fault = False
        self.receipt_readback_fault = False
        self.receipt_flush_fault = False

    def open_checked(self, path, held, **kwargs):
        assert kwargs["read_control"]
        assert kwargs["snapshot_reader"] is not kwargs["raw_writer"]
        name = path.name
        handle = (name, kwargs["raw_writer"])
        assert handle not in self.open_handles
        assert (name, not kwargs["raw_writer"]) not in self.open_handles
        self.open_handles.add(handle)
        held.callback(self.open_handles.remove, handle)
        self.events.append(("open", handle))
        return handle, SimpleNamespace(volume=1, file_id=_RAW_ID if name == "1.raw" else _RECEIPT_ID)

    def snapshot_length(self, handle, limit):
        assert handle in self.open_handles
        size = len(self.contents[handle[0]])
        if size > limit:
            raise ValueError("fixture exceeds read bound")
        return size

    def read_snapshot(self, handle, size):
        assert handle in self.open_handles and not handle[1]
        name = handle[0]
        self.events.append(("read", name))
        if name == "1.raw" and self.raw_readback_fault:
            return b"changed"
        if name == "1.receipt" and self.receipt_readback_fault:
            return b"changed"
        return self.contents[name][:size]

    def write_and_flush(self, handle, data):
        assert handle in self.open_handles and handle[1]
        name = handle[0]
        if name == "1.receipt":
            assert ("1.raw", False) in self.open_handles
            if self.receipt_flush_fault:
                raise OSError("receipt flush interrupted")
        assert not self.contents[name]
        self.contents[name] = data
        self.events.append(("flush", name))

    def publish(self, payload=b"raw", receipt=b"proof", **kwargs):
        root = SimpleNamespace(
            api=self, acl=SimpleNamespace(check=lambda _h, protected: None), volume_id="0000000000000001",
        )
        options = {
            "sequence": 1, "raw_file_id": _RAW_ID.hex(), "receipt_file_id": _RECEIPT_ID.hex(),
            "payload_limit": 4, "receipt_limit": 5, "write_and_flush": self.write_and_flush,
        }
        _publish_approved_empty_pair(
            root, Path("approved-scope"), payload=payload, receipt=receipt, **(options | kwargs),
        )


def test_pair_reopens_verified_raw_before_receipt_and_verifies_final_readback():
    pair = PairDriver()
    pair.publish(None, None)
    assert pair.contents == {"1.raw": b"", "1.receipt": b""}
    assert not pair.open_handles
    pair.events.clear()
    pair.publish()
    assert [(operation, name) for operation, name in pair.events if operation != "open"] == [
        ("flush", "1.raw"), ("read", "1.raw"), ("flush", "1.receipt"), ("read", "1.receipt"),
    ]
    assert not pair.open_handles


def test_pair_receipt_readback_mismatch_fails_after_raw_and_receipt_are_preserved():
    pair = PairDriver()
    pair.receipt_readback_fault = True

    with pytest.raises(ValueError, match="flushed receipt readback mismatch"):
        pair.publish()

    assert pair.contents == {"1.raw": b"raw", "1.receipt": b"proof"}
    assert pair.events[-1] == ("read", "1.receipt")
    assert not pair.open_handles


@pytest.mark.parametrize(
    ("payload", "receipt"),
    [(None, b"proof"), (b"raw", None), (b"", b"proof"), (b"12345", b"proof"), (b"raw", b"123456")],
)
def test_invalid_pair_input_is_rejected_before_pinning(payload, receipt):
    pair = PairDriver()
    with pytest.raises(ValueError, match="bounded payload and receipt"):
        pair.publish(payload, receipt)
    assert not pair.events


@pytest.mark.parametrize("failure", ["identity", "occupied", "raw-readback", "receipt-flush"])
def test_unsafe_or_interrupted_pairs_are_never_overwritten(failure):
    pair = PairDriver()
    options = {}
    if failure == "identity":
        options["receipt_file_id"] = "a" * 32
    elif failure == "occupied":
        pair.contents["1.raw"] = b"old"
    elif failure == "raw-readback":
        pair.raw_readback_fault = True
    else:
        pair.receipt_flush_fault = True
    with pytest.raises(OSError if failure == "receipt-flush" else ValueError):
        pair.publish(**options)
    assert not pair.contents["1.receipt"]
    assert pair.contents["1.raw"] == (
        b"old" if failure == "occupied" else b"" if failure == "identity" else b"raw"
    )
    assert not pair.open_handles
