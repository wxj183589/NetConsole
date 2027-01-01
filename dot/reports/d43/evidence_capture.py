"""Opt-in evidence capture for explicitly synthetic child programs.

Persist raw output outside a disposable fixture; never log stdin, environment
or command arguments. The caller owns authorization and private storage.
This helper does not create a Windows CONTROL directory or approve a run.
"""
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from queue import Empty, Queue
from threading import Thread


class ProtocolError(RuntimeError):
    """Missing or malformed child wire event."""


_EOF = object()
_BAD_EVENT = object()


class EvidenceProcess:
    def __init__(self, root, label, command, *, env=None, cwd=None,
                 json_events=False, cleanup_timeout=3):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", label):
            raise ValueError("invalid evidence label")
        self.directory = Path(root).resolve(strict=True) / label
        self.directory.mkdir(mode=0o700, exist_ok=False)
        self.command, self.env, self.cwd = command, env, cwd
        self.json_events = json_events
        self.cleanup_timeout = cleanup_timeout
        self.events = Queue()
        self.errors = []
        self.threads = []
        self.child = None
        self.meta = {"label": label, "pid": None, "returncode": None,
                     "timed_out": False, "forced_kill": False,
                     "readers_complete": False, "protocol_errors": 0}

    def _record(self):
        (self.directory / "receipt.json").write_text(
            json.dumps(self.meta | {"reader_errors": list(self.errors)},
                       sort_keys=True) + "\n", encoding="utf-8")

    def __enter__(self):
        started = time.monotonic()
        self.started = started
        try:
            self.child = subprocess.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=self.env, cwd=self.cwd,
            )
            self.meta["pid"] = self.child.pid
            # Thread ownership is local to this child. Stderr is always drained.
            for name, pipe in (("stdout", self.child.stdout),
                               ("stderr", self.child.stderr)):
                thread = Thread(target=self._read, args=(name, pipe), daemon=True)
                thread.start()
                self.threads.append(thread)
        except BaseException as exc:
            self.meta["start_error"] = type(exc).__name__
            self._cleanup()
            raise
        return self

    def _read(self, name, pipe):
        try:
            with (self.directory / (name + ".bin")).open("xb", buffering=0) as output:
                for line in iter(pipe.readline, b""):
                    output.write(line)
                    if self.json_events and name == "stdout":
                        try:
                            event = json.loads(line)
                            if not isinstance(event, dict):
                                raise ValueError("wire event must be an object")
                        except (ValueError, UnicodeError):
                            self.meta["protocol_errors"] += 1
                            self.events.put(_BAD_EVENT)
                        else:
                            self.events.put(event)
        except Exception as exc:
            self.errors.append(f"{name}:{type(exc).__name__}")
        finally:
            if name == "stdout":
                self.events.put(_EOF)
            pipe.close()

    def send(self, wire):
        self.child.stdin.write(wire)
        self.child.stdin.flush()

    def close_stdin(self):
        self.child.stdin.close()

    def receive_event(self, timeout):
        if not self.json_events:
            raise ValueError("JSON event capture was not enabled")
        try:
            event = self.events.get(timeout=timeout)
        except Empty:
            self.meta["timed_out"] = True
            raise TimeoutError("child event deadline exceeded") from None
        if event is _BAD_EVENT:
            raise ProtocolError("malformed stdout event; see private capture")
        if event is _EOF:
            raise ProtocolError("stdout closed before expected event")
        return event

    def wait(self, timeout):
        try:
            return self.child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.meta["timed_out"] = True
            raise

    def _cleanup(self):
        try:
            if self.child is not None:
                try:
                    if self.child.stdin and not self.child.stdin.closed:
                        self.child.stdin.close()
                except OSError as exc:
                    self.errors.append(f"stdin:{type(exc).__name__}")
                if self.child.poll() is None:
                    self.meta["forced_kill"] = True
                    try:
                        self.child.kill()
                        self.child.wait(timeout=self.cleanup_timeout)
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        self.errors.append(f"cleanup:{type(exc).__name__}")
                self.meta["returncode"] = self.child.poll()
            deadline = time.monotonic() + self.cleanup_timeout
            for thread in self.threads:
                thread.join(max(0, deadline - time.monotonic()))
            self.meta["readers_complete"] = (
                len(self.threads) == 2 and not any(t.is_alive() for t in self.threads)
                and not self.errors
            )
        finally:
            self.meta["elapsed_seconds"] = round(time.monotonic() - self.started, 6)
            self._record()

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.meta["caller_error"] = exc_type.__name__
        self._cleanup()
        if exc_type is None and (self.meta["forced_kill"] or
                                not self.meta["readers_complete"] or
                                self.meta["protocol_errors"]):
            raise ProtocolError("capture not clean; inspect receipt")


def snapshot_manifest(root, relative_files, destination):
    """Hash explicitly named synthetic fixture files before teardown, no copy.

    The caller must call this while fixture ownership is still held.
    Do not use on genuine data, untrusted paths or concurrent writers.
    """
    root = Path(root).resolve(strict=True)
    records = []
    for name in relative_files:
        rel = Path(name)
        if rel.is_absolute() or not rel.parts or ".." in rel.parts:
            raise ValueError("only relative fixture paths")
        path = root
        for component in rel.parts:
            path /= component
            if path.is_symlink():
                raise ValueError("symlink in fixture path")
        if not path.is_file() or path.resolve().relative_to(root) != rel:
            raise ValueError("invalid fixture file")
        with path.open("rb") as stream:
            size_before = path.stat().st_size
            hash_state = hashlib.sha256()
            size_after = 0
            for block in iter(lambda: stream.read(65536), b""):
                hash_state.update(block)
                size_after += len(block)
            digest = hash_state.hexdigest()
        if size_before != size_after or size_after != path.stat().st_size:
            raise ValueError("fixture size changed during hashing")
        records.append({"path": rel.as_posix(), "bytes": size_after, "sha256": digest})
    with Path(destination).open("x", encoding="utf-8") as out:
        json.dump(records, out, sort_keys=True, indent=2)
        out.write("\n")
    return records
