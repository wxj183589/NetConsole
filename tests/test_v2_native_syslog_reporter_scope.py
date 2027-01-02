"""In-memory current reporter scope tests; no networking or native file access."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from test_v2_native_syslog_link_evidence import (
    NativeSyslogLinkEvidenceTests as FrameFixtures,
)

from netconsole.backend import v2_native_syslog_reporter_scope as scope
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories.v2_product_runtime_targets import (
    RuntimeCollectionTarget,
    RuntimeTargetPreview,
)


class NativeSyslogReporterScopeTests(TestCase):
    def setUp(self):
        fixture = FrameFixtures()
        fixture.setUp()
        self.reporter, self.admission = fixture.reporter, fixture.admission
        self.launch = "a" * 32
        self.runtime = object.__new__(ProductRuntimeAdmission)
        self.runtime.launch_id = self.launch
        self.runtime.enrollment = SimpleNamespace(site_id=1)
        self.live = True
        self.site = SimpleNamespace(site_id=1, active=lambda: self.live, transaction_guard=self.guard)
        self.identity = SimpleNamespace(source_id=8, generation_id=9)
        self.runtime.hold_site = self.hold_site
        self.runtime.hold_local_source = self.hold_local_source
        self.selected = RuntimeTargetPreview(6, 7, "PRIMARY", "192.0.2.1", "mr", 11)
        self.target = RuntimeCollectionTarget(6, 7, 8, 9, 10, "PRIMARY", "192.0.2.1", "mr")
        self.read_preview = self.enterContext(patch.object(scope, "preview_runtime_target", return_value=self.selected))
        self.read_target = self.enterContext(patch.object(scope, "resolve_runtime_target", return_value=self.target))
        self.held = False
        self.guarded = False

    @contextmanager
    def hold_site(self):
        self.held = True
        try:
            yield self.site, None, None
        finally:
            self.held = False

    @contextmanager
    def guard(self):
        self.assertTrue(self.held)
        self.guarded = True
        try:
            yield
        finally:
            self.guarded = False

    @contextmanager
    def hold_local_source(self, site):
        self.assertTrue(self.guarded)
        self.assertIs(site, self.site)
        yield self.identity

    def verify(self, **overrides):
        return scope.require_current_native_syslog_reporter(self.runtime, **({
            "expected_launch_id": self.launch, "current_admission": self.admission,
            "selected_endpoint": self.selected, "independently_verified_live_reporter": self.reporter,
        } | overrides))

    def test_exact_native_scope_returns_existing_object_and_uses_ids_not_ip(self):
        self.assertIs(self.verify(), self.reporter)
        self.assertFalse(self.held)
        self.read_preview.assert_called_once_with(self.site, 6, 7)
        self.read_target.assert_called_once_with(self.site, 6, 7, source_id=8, generation_id=9)

    def test_client_record_and_absent_provenance_never_read_targets(self):
        for invalid in (None, {"source_ip": self.reporter.envelope.source_ip}):
            with self.subTest(invalid=invalid), self.assertRaises(PermissionError):
                self.verify(independently_verified_live_reporter=invalid)
        self.read_preview.assert_not_called()
        self.read_target.assert_not_called()

    def test_wrong_launch_admission_frame_receipt_or_selected_identity_rejected(self):
        for overrides in (
            {"expected_launch_id": "b" * 32}, {"current_admission": replace(self.admission, site_id=2)},
            {"current_admission": replace(self.admission, run_id=9)},
            {"selected_endpoint": replace(self.selected, address_id=8)},
            {"selected_endpoint": replace(self.selected, role="BACKUP")},
            {"independently_verified_live_reporter": replace(
                self.reporter, receipt=replace(self.reporter.receipt, sequence=9),
            )},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(PermissionError):
                self.verify(**overrides)
        self.read_preview.assert_not_called()
        self.read_target.assert_not_called()

    def test_current_source_role_revision_and_binding_must_still_match(self):
        self.identity.generation_id = 10
        with self.assertRaises(PermissionError):
            self.verify()
        self.read_preview.assert_not_called()
        self.identity.generation_id = 9
        for endpoint in (replace(self.selected, role="BACKUP"), replace(self.selected, role_revision=12),
                         replace(self.selected, address="192.0.2.2")):
            with self.subTest(endpoint=endpoint), self.assertRaises(PermissionError):
                self.read_preview.return_value = endpoint
                self.verify()
        self.read_target.assert_not_called()
        self.read_preview.return_value = self.selected
        self.read_target.return_value = replace(self.target, local_device_id=11)
        with self.assertRaises(PermissionError):
            self.verify()

    def test_lease_loss_and_repository_rejection_are_not_hidden(self):
        def close(*args, **kwargs):
            self.live = False
            return self.target

        self.read_target.side_effect = close
        with self.assertRaises(PermissionError):
            self.verify()
        self.live = True
        self.read_target.side_effect = PermissionError("closed or ambiguous registered endpoint")
        with self.assertRaisesRegex(PermissionError, "closed or ambiguous"):
            self.verify()
