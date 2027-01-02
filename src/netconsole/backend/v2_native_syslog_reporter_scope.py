"""Recheck an independently verified live reporter; not installed by Product.

Only trusted Core callers already holding live frame provenance may call here.
A typed reporter, Syslog admission, durable receipt, local source identity and
matching IP do not authenticate a UDP sender. This module cannot establish
frame provenance, reconstruct it from History, or issue a reporter or grant.
"""

from hashlib import sha256

from netconsole.application.rail_transit.v2_native_syslog_link_evidence import (
    VerifiedNativeSyslogReporter,
)
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories.v2_product_runtime_targets import (
    RuntimeCollectionTarget,
    RuntimeTargetPreview,
    preview_runtime_target,
    resolve_runtime_target,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogRawAdmission,
)


def require_current_native_syslog_reporter(
    runtime: ProductRuntimeAdmission, *, expected_launch_id: str,
    current_admission: IntegerSyslogRawAdmission, selected_endpoint: RuntimeTargetPreview,
    independently_verified_live_reporter: VerifiedNativeSyslogReporter | None,
) -> VerifiedNativeSyslogReporter:
    """Return only the original binding after a point-in-time Core lease check.

    Admission and the selected endpoint must come from the current Core owner,
    not caller DTOs or old bindings. No callback is registered here. The caller
    remains responsible for ensuring the same live admission at consumption.
    """
    reporter = independently_verified_live_reporter
    if (type(runtime) is not ProductRuntimeAdmission or type(current_admission) is not IntegerSyslogRawAdmission
            or type(selected_endpoint) is not RuntimeTargetPreview or type(reporter) is not VerifiedNativeSyslogReporter):
        raise PermissionError("independently verified live Syslog reporter and current Core scope required")
    if (type(expected_launch_id) is not str or runtime.launch_id != expected_launch_id
            or current_admission.site_id != runtime.enrollment.site_id):
        raise PermissionError("current Syslog site or launch changed")
    envelope, receipt = reporter.envelope, reporter.receipt
    scope = (current_admission.site_id, current_admission.run_id, current_admission.session_id,
             current_admission.raw_stream_id)
    if ((envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id) != scope
            or (receipt.site_id, receipt.run_id, receipt.session_id, receipt.raw_stream_id,
                receipt.sequence, receipt.raw_sha256, receipt.raw_byte_length) != (
                    *scope, envelope.sequence, sha256(envelope.payload).hexdigest(), len(envelope.payload),
                )):
        raise PermissionError("verified reporter frame differs from current Syslog admission or receipt")
    if (reporter.device_id, reporter.address_id, reporter.role) != (
        selected_endpoint.device_id, selected_endpoint.address_id, selected_endpoint.role,
    ):
        raise PermissionError("verified reporter differs from selected Syslog endpoint")

    with runtime.hold_site() as (site, _, __), site.transaction_guard(), runtime.hold_local_source(site) as identity:
        if not site.active() or site.site_id != current_admission.site_id or runtime.launch_id != expected_launch_id:
            raise PermissionError("current Syslog Product lease changed")
        if (identity.source_id, identity.generation_id) != (reporter.source_id, reporter.generation_id):
            raise PermissionError("verified reporter source/generation is not current")
        device, address = selected_endpoint.device_id, selected_endpoint.address_id
        current = preview_runtime_target(site, device, address)
        if current != selected_endpoint or envelope.source_ip != current.address:
            raise PermissionError("selected endpoint no longer matches the verified report")
        target = resolve_runtime_target(
            site, device, address, source_id=identity.source_id, generation_id=identity.generation_id,
        )
        if target != RuntimeCollectionTarget(
            device, address, reporter.source_id, reporter.generation_id, reporter.local_device_id,
            current.role, current.address, current.kind,
        ):
            raise PermissionError("verified reporter native target binding changed")
        if not site.active() or runtime.launch_id != expected_launch_id:
            raise PermissionError("current Syslog Product lease ended")
    return reporter
