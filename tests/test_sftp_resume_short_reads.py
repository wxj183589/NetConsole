import io
import json
import threading
from types import SimpleNamespace

import pytest

from netconsole.services.sftp_resume import download_checkpoint


class ShortReader(io.BytesIO):
    def read(self, size):
        return super().read(min(size, 3))


@pytest.mark.parametrize(
    ("prefix", "verification_data", "error"),
    [
        (b"", b"abcdefghij", None),
        (b"abcdef", b"abcdefghij", None),
        (b"abcXef", b"abcdefghij", "前缀"),
        (b"", b"abcdefghi", "长度"),
        (b"", b"abcdefghiZ", "SHA-256"),
    ],
)
def test_checkpoint_checks_byte_content_across_short_reads(tmp_path, prefix, verification_data, error):
    payload = b"abcdefghij"
    reads = iter((payload, verification_data))
    attrs = SimpleNamespace(st_size=len(payload), st_mtime=123)
    sftp = SimpleNamespace(
        stat=lambda path: attrs,
        open=lambda path, mode: ShortReader(next(reads)),
    )
    service = SimpleNamespace(_require_sftp=lambda: sftp)
    destination = tmp_path / "result.bin"
    checkpoint = tmp_path / "download.part"
    if prefix:
        checkpoint.write_bytes(prefix)
        checkpoint.with_suffix(".identity.json").write_text(
            json.dumps({"size": len(payload), "mtime": 123}), encoding="utf-8"
        )

    args = (service, "/remote.bin", destination, checkpoint, threading.Event(), lambda *args: None)
    if error:
        with pytest.raises((ValueError, OSError), match=error):
            download_checkpoint(*args)
        assert not destination.exists()
        assert checkpoint.is_file()
    else:
        assert download_checkpoint(*args) == destination
        assert destination.read_bytes() == payload
        assert not checkpoint.exists()
