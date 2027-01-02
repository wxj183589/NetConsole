"""RC ownership admission checks use disposable paths and synthetic owner records."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from netconsole.core.rc_storage_admission import RcStorageRejected, admit_owned_rc_storage
from scripts.build.prepare_rc_stage import identity_plan


_ROOT = Path(__file__).resolve().parents[1]
_MANIFEST = _ROOT / "apps" / "desktop_electron" / "build" / "rc-test-identity.json"
_MARKER = ".netconsole-rc-owner.json"


class RcStorageAdmissionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.anchor = Path(directory.name).resolve()
        self.manifest = json.loads(_MANIFEST.read_text(encoding="utf-8"))

    def _seed(self, identity, role):
        key = "profileNamespace" if role == "profile" else "backendDataNamespace"
        directory = self.anchor / identity[key]
        directory.mkdir()
        value = {key: identity[key] for key in ("schemaVersion", "flavor", "artifactKind", "appId")}
        value.update(namespace=directory.name, role=role)
        (directory / _MARKER).write_text(json.dumps(value), encoding="utf-8")
        return directory

    def test_pair_admitted_for_each_edition_without_touching_legacy_sentinels(self):
        legacy = self.anchor / "NetConsole"
        legacy.mkdir()
        sentinel = legacy / "synthetic-db"
        sentinel.write_bytes(b"unchanged")
        for kind in ("installed", "portable"):
            with self.subTest(kind=kind):
                identity = identity_plan(self.manifest, kind)
                profile, backend = (self._seed(identity, role) for role in ("profile", "backend"))
                result = admit_owned_rc_storage(self.anchor, identity)
                self.assertEqual((result.profile, result.backend), (profile, backend))
                self.assertEqual(list(profile.iterdir()), [profile / _MARKER])
                self.assertEqual(list(backend.iterdir()), [backend / _MARKER])
        self.assertEqual(sentinel.read_bytes(), b"unchanged")

    def test_missing_peer_marker_does_not_create_or_discover_a_fallback(self):
        identity = identity_plan(self.manifest, "installed")
        profile = self._seed(identity, "profile")
        legacy = self.anchor / "NetConsole"
        legacy.mkdir()
        (legacy / _MARKER).write_bytes((profile / _MARKER).read_bytes())
        with self.assertRaises(RcStorageRejected):
            admit_owned_rc_storage(self.anchor, identity)
        self.assertFalse((self.anchor / identity["backendDataNamespace"]).exists())

    def test_rejects_cross_role_and_cross_artifact_marker(self):
        identity = identity_plan(self.manifest, "installed")
        profile, backend = (self._seed(identity, role) for role in ("profile", "backend"))
        portable = self._seed(identity_plan(self.manifest, "portable"), "backend")
        for foreign in (profile, portable):
            with self.subTest(foreign=foreign.name):
                (backend / _MARKER).write_bytes((foreign / _MARKER).read_bytes())
                with self.assertRaises(RcStorageRejected):
                    admit_owned_rc_storage(self.anchor, identity)

    def test_invalid_or_aliased_namespace_rejected_before_access(self):
        identity = identity_plan(self.manifest, "installed")
        for candidate in ("../NetConsole", identity["profileNamespace"].upper(), str(self.anchor)):
            with self.subTest(candidate=candidate):
                with self.assertRaises(RcStorageRejected):
                    admit_owned_rc_storage(self.anchor, {**identity, "backendDataNamespace": candidate})
        with self.assertRaises(RcStorageRejected):
            admit_owned_rc_storage(Path("relative"), identity)
        self.assertEqual(list(self.anchor.iterdir()), [])

    def test_rejects_directory_symlink(self):
        identity = identity_plan(self.manifest, "portable")
        self._seed(identity, "profile")
        alternate = self.anchor / "NetConsole"
        alternate.mkdir()
        redirect = self.anchor / identity["backendDataNamespace"]
        try:
            redirect.symlink_to(alternate, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Directory links unavailable: {exc.__class__.__name__}")
        with self.assertRaises(RcStorageRejected):
            admit_owned_rc_storage(self.anchor, identity)
        self.assertEqual(list(alternate.iterdir()), [])

    def test_rejects_owner_file_reused_through_hardlink(self):
        identity = identity_plan(self.manifest, "portable")
        self._seed(identity, "profile")
        backend = self._seed(identity, "backend")
        try:
            os.link(backend / _MARKER, self.anchor / "duplicate-owner")
        except OSError as exc:
            self.skipTest(f"Hardlinks unavailable: {exc.__class__.__name__}")
        with self.assertRaises(RcStorageRejected):
            admit_owned_rc_storage(self.anchor, identity)

    def test_rejects_invalid_oversized_or_non_json_owner_records(self):
        identity = identity_plan(self.manifest, "portable")
        self._seed(identity, "profile")
        backend = self._seed(identity, "backend")
        for content in (b"{}", b"{\x00}", b" " * 2049):
            (backend / _MARKER).write_bytes(content)
            with self.assertRaises(RcStorageRejected):
                admit_owned_rc_storage(self.anchor, identity)
