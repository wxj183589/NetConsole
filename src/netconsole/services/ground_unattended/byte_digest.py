"""SHA-256 of already-authorized Ground files and uncompressed ZIP members."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import BinaryIO
from zipfile import ZipFile


def _sha256_stream(handle: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return _sha256_stream(handle)


def zip_member_sha256(archive: ZipFile, name: str) -> str:
    with archive.open(name, "r") as handle:
        return _sha256_stream(handle)
