import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from evidence_capture import EvidenceProcess, ProtocolError, snapshot_manifest


def command(code):
    return [sys.executable, "-u", "-c", code]


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def receipt(self, label):
        return json.loads((self.root / label / "receipt.json").read_bytes())

    def test_normal_handshake_and_binary_stderr(self):
        program = """
import json, sys
msg = json.loads(sys.stdin.readline())
sys.stdout.buffer.write((json.dumps({"event": msg["event"]}) + "\\n").encode()); sys.stdout.flush()
sys.stderr.buffer.write(b"diagnostic\\xff\\n")
sys.stderr.flush()
"""
        with EvidenceProcess(self.root, "normal", command(program), json_events=True) as p:
            p.send(b'{"event":"listening","secret":"never-record-stdin"}\n')
            p.close_stdin()
            self.assertEqual(p.receive_event(timeout=3), {"event": "listening"})
            self.assertEqual(p.wait(3), 0)
        self.assertEqual((p.directory / "stdout.bin").read_bytes(), b'{"event": "listening"}\n')
        self.assertEqual((p.directory / "stderr.bin").read_bytes(), b"diagnostic\xff\n")
        receipt = self.receipt("normal")
        self.assertTrue(receipt["readers_complete"])
        self.assertFalse(receipt["forced_kill"])
        self.assertEqual(receipt["returncode"], 0)
        self.assertNotIn("secret", str(receipt))

    def test_nonzero_with_exact_binary_capture(self):
        program = "import sys; sys.stdout.buffer.write(b'partial\\xff'); sys.stderr.write('failed'); raise SystemExit(7)"
        with EvidenceProcess(self.root, "first-run", command(program)) as p:
            p.close_stdin()
            self.assertEqual(p.wait(3), 7)
        self.assertEqual((p.directory / "stdout.bin").read_bytes(), b"partial\xff")
        self.assertEqual((p.directory / "stderr.bin").read_bytes(), b"failed")
        self.assertEqual(self.receipt("first-run")["returncode"], 7)

    def test_bad_json_reported_before_deadline(self):
        with self.assertRaises(ProtocolError):
            with EvidenceProcess(self.root, "bad-event", command("import sys; sys.stdout.buffer.write(b'not json\\n')"), json_events=True) as p:
                p.receive_event(3)
        self.assertEqual((p.directory / "stdout.bin").read_bytes(), b"not json\n")
        self.assertEqual(self.receipt("bad-event")["protocol_errors"], 1)

    def test_eof_is_not_a_timeout(self):
        with self.assertRaises(ProtocolError):
            with EvidenceProcess(self.root, "eof", command("pass"), json_events=True) as p:
                p.receive_event(3)
        self.assertFalse(self.receipt("eof")["timed_out"])

    def test_timeout_marks_forced_kill_and_preserves_partial_outputs(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            with EvidenceProcess(self.root, "deadline", command(
                "import sys, time; sys.stdout.buffer.write(b'partial\\n'); sys.stdout.flush(); time.sleep(30)"
            )) as p:
                p.wait(.5)
        receipt = self.receipt("deadline")
        self.assertTrue(receipt["timed_out"])
        self.assertTrue(receipt["forced_kill"])
        self.assertTrue(receipt["readers_complete"])
        self.assertIsNotNone(receipt["returncode"])
        self.assertEqual((p.directory / "stdout.bin").read_bytes(), b"partial\n")

    def test_error_cannot_reuse_output_label(self):
        with EvidenceProcess(self.root, "unique", command("pass")) as p:
            self.assertEqual(p.wait(3), 0)
        original = (p.directory / "receipt.json").read_bytes()
        with self.assertRaises(FileExistsError):
            EvidenceProcess(self.root, "unique", command("pass"))
        with self.assertRaises(ValueError):
            EvidenceProcess(self.root, "../outside", command("pass"))
        self.assertEqual((p.directory / "receipt.json").read_bytes(), original)

    def test_snapshot_before_cleanup_does_not_copy_fixture_bytes(self):
        with tempfile.TemporaryDirectory() as fixture:
            src = Path(fixture)
            (src / "synthetic.bin").write_bytes(b"synthetic")
            dst = self.root / "manifest.json"
            rows = snapshot_manifest(src, ["synthetic.bin"], dst)
            self.assertEqual(rows[0]["sha256"], hashlib.sha256(b"synthetic").hexdigest())
            with self.assertRaises(FileExistsError):
                snapshot_manifest(src, ["synthetic.bin"], dst)
            with self.assertRaises(ValueError):
                snapshot_manifest(src, ["../outside"], self.root / "bad.json")
        self.assertEqual(json.loads(dst.read_bytes()), rows)

    def test_non_json_stderr_does_not_break_wire(self):
        code = 'import sys; sys.stderr.buffer.write(' + repr(b'notice\n') + '); sys.stdout.buffer.write(' + repr(json.dumps({'event': 'closed'}).encode()+b'\n') + ')'
        with EvidenceProcess(self.root, "stderr", command(code), json_events=True) as p:
            self.assertEqual(p.receive_event(3), {"event": "closed"})
            self.assertEqual(p.wait(3), 0)
        self.assertEqual(self.receipt("stderr")["protocol_errors"], 0)
        self.assertEqual((p.directory / "stderr.bin").read_bytes(), b"notice\n")


if __name__ == "__main__":
    unittest.main()
