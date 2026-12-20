import json
from threading import Event
from time import monotonic

import pytest

from netconsole.core.ping.fping_v5_finite import _capture


def _fixture():
    replies = [
        {"resp": {"host": "127.0.0.1", "seq": seq, "size": 64, "rtt": 0.02}}
        for seq in range(3)
    ]
    return [json.dumps(row).encode() + b"\r\n" for row in [
        *replies, {"summary": {"host": "127.0.0.1", "xmt": 3, "rcv": 3, "loss": 0}},
    ]]


def test_finite_batch_preserves_all_frames_even_when_a_frame_crosses_two_reads():
    lines = _fixture()
    payload = b"".join(lines)
    stream = iter([payload[:7], b"", payload[7:], None])
    result = []
    assert _capture(
        lambda: next(stream), lambda: 0, lambda line, stamp, timeout: result.append((line, stamp, timeout)),
        Event(), monotonic() + 1,
    ) == 4
    assert [row[0] for row in result] == lines
    assert all(row[1] and row[2] == 100 for row in result)


@pytest.mark.parametrize("variant", [
    "duplicate", "wrong_sequence", "wrong_target", "extra", "partial", "bad_summary",
    "wrong_exit", "ambiguous", "timeout", "missing_stdout_eof", "unconfirmed_exit",
])
def test_bad_output_or_completion_cannot_return_a_seal_count(variant):
    lines = _fixture()
    if variant == "duplicate":
        lines[0] = lines[0].replace(b'"seq": 0', b'"seq": 0, "seq": 0')
    elif variant == "wrong_sequence":
        lines[1] = lines[1].replace(b'"seq": 1', b'"seq": 0')
    elif variant == "wrong_target":
        lines[1] = lines[1].replace(b"127.0.0.1", b"127.0.0.2")
    elif variant == "extra":
        lines.append(lines[-1])
    elif variant == "partial":
        lines[-1] = lines[-1][:-2]
    elif variant == "bad_summary":
        lines[-1] = lines[-1].replace(b'"rcv": 3', b'"rcv": 2')
    elif variant == "ambiguous":
        lines[0] = lines[0].replace(b'{"resp"', b'{"timeout":{},"resp"')
    elif variant == "timeout":
        lines[0] = b'{"timeout":{"host":"127.0.0.1","seq":0}}\n'
    eof = variant != "missing_stdout_eof"
    stream = iter([b"".join(lines)])
    result = []
    err = TimeoutError if variant in {"missing_stdout_eof", "unconfirmed_exit"} else ValueError
    with pytest.raises(err):
        _capture(
            lambda: next(stream, None if eof else b""),
            lambda: None if variant == "unconfirmed_exit" else (1 if variant == "wrong_exit" else 0),
            lambda line, *_: result.append(line),
            Event(),
            monotonic() + 0.25,
        )
    assert result and len(result) <= 4
    if variant in {"wrong_exit", "missing_stdout_eof", "unconfirmed_exit"}:
        assert result == lines  # durable frame count alone is not completion
    if variant == "partial":
        assert result == lines[:3]


def test_cancelled_capture_cannot_complete():
    stopped = Event()
    stopped.set()
    with pytest.raises(TimeoutError):
        _capture(lambda: b"", lambda: None, lambda *_: pytest.fail("write after cancellation"),
                 stopped, monotonic() + 1)
