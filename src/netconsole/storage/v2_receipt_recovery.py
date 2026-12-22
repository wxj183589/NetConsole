"""Budgeted traversal of one adopted TEST receipt authority. No raw writes or cleanup."""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass

from netconsole.core.v2_collection_engine import DispatchAdmission, DurableReceipt, Received
from netconsole.core.v2_identity_contract import MAX_SAFE_INTEGER, ObservationKey
from netconsole.storage.v2_collection_file_raw import _GENERATION_SEAL, _SOURCE_DESCRIPTOR, FileReceiptSink, _directory

_NAME = re.compile(r"([1-9][0-9]{0,15})\.(raw|json)\Z")
_STAGE = re.compile(r"\.[1-9][0-9]{0,15}\.(?:raw|json)\.[a-zA-Z0-9_-]{8}\.tmp\Z")


@dataclass(frozen=True, slots=True)
class RecoveryIssue:
    sequence: int | None
    reason: str


@dataclass(frozen=True, slots=True)
class RecoveryPage:
    entries_examined: int
    notifications: int
    pending_sequence: int | None
    disposition: str
    issues: tuple[RecoveryIssue, ...]


class ReceiptRecoveryScan:
    """One caller/context at a time. Memory cursor is not a durable high-water mark.

    No sequence ordering is assumed: disks need not enumerate in capture order.
    Start a fresh pass after process failure; the versioned projector is idempotent.
    End-of-directory is not a certificate of completeness for an active writer.
    """

    def __init__(self, sink: FileReceiptSink):
        if type(sink) is not FileReceiptSink:
            raise ValueError("exact scoped TEST receipt authority required")
        self.sink = sink
        self._entries = None
        self._fd: int | None = None
        self._pending: ObservationKey | None = None
        self._exhausted = False

    def __enter__(self):
        if self._entries is not None or self._exhausted:
            raise RuntimeError("recovery scan is single use")
        with self.sink._validated():
            if os.name == "nt":
                # Windows CRT has no O_DIRECTORY and cannot safely expose a
                # directory handle to scandir. The sink's reparse check is
                # repeated before every page below.
                self.sink._guard()
                self._entries = os.scandir(self.sink.stream_root)
                self._fd = None
            else:
                fd = os.open(self.sink.stream_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    self._entries = os.scandir(fd)
                except BaseException:
                    os.close(fd)
                    raise
                self._fd = fd
        return self

    def __exit__(self, *args):
        try:
            if self._entries is not None:
                self._entries.close()
        finally:
            if self._fd is not None:
                os.close(self._fd)
            self._fd = self._entries = None
            self._pending = None
            self._exhausted = True

    def page(self, submit: Callable[[Received, DurableReceipt], DispatchAdmission], *, limit: int = 8) -> RecoveryPage:
        """Up to limit units (including pending notification retry), <=4 MiB raw each."""
        if self._entries is None:
            raise RuntimeError("use a recovery scan context")
        if type(limit) is not int or not 1 <= limit <= 32 or not callable(submit):
            raise ValueError("invalid recovery page")
        # Guard against mode/root changes even on pages containing no receipt.
        with self.sink._validated():
            if self._fd is None:
                self.sink._guard()
                _directory(self.sink.stream_root)
            elif not os.path.samestat(os.fstat(self._fd), self.sink.stream_root.stat()):
                raise ValueError("stream authority changed during scan")
        issues = []
        entries = sent = 0
        state = "END_OF_DIRECTORY" if self._exhausted else "MORE"
        for _ in range(limit):
            if self._exhausted:
                break
            if self._pending is None:
                entry = next(self._entries, None)
                if entry is None:
                    self._exhausted = True
                    state = "END_OF_DIRECTORY"
                    break
                entries += 1
                # The final seal is not a dispatch ticket or a guarantee this
                # best-effort scan reached every observation; verify separately.
                if entry.name in {".capture.lock", _GENERATION_SEAL, _SOURCE_DESCRIPTOR}:
                    continue
                match = _NAME.fullmatch(entry.name)
                if match is None:
                    reason = "UNPUBLISHED_STAGE" if _STAGE.fullmatch(entry.name) else "UNKNOWN_ENTRY"
                    issues.append(RecoveryIssue(None, reason))
                    continue
                n = int(match[1])
                if n > MAX_SAFE_INTEGER:
                    issues.append(RecoveryIssue(None, "INVALID_SEQUENCE"))
                    continue
                key = ObservationKey(self.sink.stream, n)
                if match[2] == "raw":
                    # Cooperating publisher holds the same lock through raw+receipt publication.
                    with self.sink._validated():
                        try:
                            if self._fd is None:
                                os.stat(self.sink.stream_root / f"{n}.json", follow_symlinks=False)
                            else:
                                os.stat(f"{n}.json", dir_fd=self._fd, follow_symlinks=False)
                        except FileNotFoundError:
                            issues.append(RecoveryIssue(n, "RAW_WITHOUT_RECEIPT"))
                    continue
                self._pending = key
            try:
                verified = self.sink.replay(self._pending)
            except (ValueError, OSError, TypeError, KeyError, RecursionError):
                # Do not use a raw body, filename or recomputed hash as a substitute for a receipt.
                issues.append(RecoveryIssue(self._pending.sequence, "UNVERIFIED_RECEIPT"))
                self._pending = None
                continue
            try:
                result = submit(verified.received, verified.receipt)
            except Exception:
                result = None
            if result is DispatchAdmission.SATURATED or result is DispatchAdmission.STOPPED:
                state = result.value
                break
            if result is not DispatchAdmission.ACCEPTED and result is not DispatchAdmission.ALREADY_ACTIVE:
                state = "DISPATCH_FAILED"
                issues.append(RecoveryIssue(self._pending.sequence, state))
                break
            sent += 1
            self._pending = None
        return RecoveryPage(entries, sent, self._pending.sequence if self._pending else None, state, tuple(issues))
