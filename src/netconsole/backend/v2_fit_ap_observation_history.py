"""One original AC Task's typed AP observations; no current AP/address lookup.

This consumer is intentionally not installed until the typed History writer and
the original resource ordinal contract are approved together.
"""
from hashlib import sha256
from io import BytesIO
from itertools import islice
from copy import deepcopy

from openpyxl import load_workbook
from netconsole.application.rail_transit.v2_persistent_ac_resources import verify_ac_resource_readback
from netconsole.application.rail_transit.v2_fit_ap_inventory_export import MAX_BYTES, MAX_ROWS, build_fit_ap_observation_workbook
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw_evidence


def _freeze_task_ap_observations(site, *, ac_id, fit_ap_id, task_id, session_id, receipt_sha256,
                                 subject_reader, observation_reader):
    """Consume original typed subjects supplied by B's exact History reader.

    subject_reader is required: no legacy/current fallback when the new binding
    is unavailable. observation_reader must reconcile kind/ordinal with original
    Raw; this consumer does not guess the pending writer's ordinal layout.
    """
    for identity in (ac_id, fit_ap_id, task_id, session_id):
        require_id(identity)
    if (not isinstance(receipt_sha256, str)
            or len(receipt_sha256) != 64 or any(c not in "0123456789abcdef" for c in receipt_sha256)):
        raise ValueError("exact bounded AP observation selection required")
    item, payload, _receipt = read_exact_persisted_task_raw_evidence(site, task_id, session_id, receipt_sha256)
    if ((item.site_id, item.task_id, item.session_id, item.raw_receipt_sha256)
            != (site.site_id, task_id, session_id, receipt_sha256)
            or item.operation != "AC_FIT_AP_RESOURCES"
            or item.device_id != ac_id or item.outcome != "OBSERVED"):
        raise ValueError("original AC execution does not match AP History scope")
    verify_ac_resource_readback(site, item, payload)
    # Bound consumption before materializing caller-provided iterators.
    subjects = tuple(islice(subject_reader(site, task_id=task_id, session_id=session_id), MAX_ROWS + 1))
    if len(subjects) > MAX_ROWS:
        raise ValueError("original AP observation count exceeds bound")
    resource_items = tuple(islice(observation_reader(item, payload).items(), MAX_ROWS + 1))
    if len(resource_items) > MAX_ROWS:
        raise ValueError("original AP observation count exceeds bound")
    resources = dict(resource_items)
    ordinals = set()
    rows = []
    for subject in subjects:
        if (getattr(subject, "task_id", None), getattr(subject, "session_id", None),
                getattr(subject, "raw_receipt_sha256", None)) != (task_id, session_id, receipt_sha256):
            raise ValueError("AP subject original Task/Session/receipt differs")
        require_id(subject.fit_ap_id)
        if subject.entity_kind != "FIT_AP" or subject.ac_id != ac_id:
            raise ValueError("AP subject differs from original AC execution")
        ordinal = require_id(subject.observation_ordinal)
        key = (subject.observation_kind, ordinal)
        if key in ordinals or key not in resources:
            raise ValueError("AP original resource ordinal conflicts or exceeds Raw")
        ordinals.add(key)
        observation = resources[key]
        if (observation.get("task_id"), observation.get("session_id"), observation.get("raw_receipt_sha256"),
                observation.get("observation_kind"), observation.get("observation_ordinal")) != (
                    task_id, session_id, receipt_sha256, *key):
            raise ValueError("AP observation original binding differs")
        if subject.fit_ap_id == fit_ap_id:
            rows.append({"entity_kind": "FIT_AP", "fit_ap_id": encode_id(fit_ap_id), "ac_id": encode_id(ac_id),
                         "task_id": encode_id(subject.task_id), "session_id": encode_id(subject.session_id),
                         "observation_kind": subject.observation_kind, "observation_ordinal": ordinal,
                         "observed_at_ns": str(item.observed_at_ns),
                         "source_id": encode_id(item.source_id), "generation_id": encode_id(item.generation_id),
                         "raw_receipt_sha256": receipt_sha256, "raw_sha256": sha256(payload).hexdigest(),
                         "raw_locator": item.raw_locator, "resource": deepcopy(observation["resource"])})
    if len({row["observation_kind"] for row in rows}) > 1:
        raise ValueError("single-kind original Task slice required")
    rows.sort(key=lambda row: row["observation_ordinal"])
    if not site.active():
        raise PermissionError("AP History scope ended")
    return rows


def read_task_ap_observations(site, *, ac_id, fit_ap_id, task_id, session_id, receipt_sha256,
                              subject_reader, observation_reader, after_ordinal=0, limit=100):
    """Page one bounded frozen original Task selection; never use current AP state."""
    if type(after_ordinal) is not int or after_ordinal < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("exact bounded AP observation selection required")
    rows = _freeze_task_ap_observations(
        site, ac_id=ac_id, fit_ap_id=fit_ap_id, task_id=task_id, session_id=session_id,
        receipt_sha256=receipt_sha256, subject_reader=subject_reader, observation_reader=observation_reader,
    )
    if after_ordinal and after_ordinal not in {row["observation_ordinal"] for row in rows}:
        raise ValueError("AP observation cursor is outside original typed scope")
    remaining = [row for row in rows if row["observation_ordinal"] > after_ordinal]
    page = remaining[:limit]
    if not site.active():
        raise PermissionError("AP History scope ended")
    return {"site_id": encode_id(site.site_id), "ac_id": encode_id(ac_id), "entity_kind": "FIT_AP",
            "fit_ap_id": encode_id(fit_ap_id), "task_id": encode_id(task_id), "session_id": encode_id(session_id),
            "raw_receipt_sha256": receipt_sha256, "items": page,
            "next_after_ordinal": page[-1]["observation_ordinal"] if len(remaining) > limit else None}


def export_task_ap_observations(site, *, ac_id, fit_ap_id, task_id, session_id, receipt_sha256,
                                subject_reader, observation_reader):
    """Reuse the same selection and mature observation workbook; no Current reread."""
    rows = _freeze_task_ap_observations(
        site, ac_id=ac_id, fit_ap_id=fit_ap_id, task_id=task_id, session_id=session_id,
        receipt_sha256=receipt_sha256, subject_reader=subject_reader, observation_reader=observation_reader,
    )
    if not rows:
        raise ValueError("no verified original AP observations to export")
    first = rows[0]
    current = {"status": "observed", "items": [row["resource"] for row in rows],
               "observed_at_ns": int(first["observed_at_ns"]), "source_id": first["source_id"],
               "generation_id": first["generation_id"], "evidence": first["raw_sha256"]}
    payload = build_fit_ap_observation_workbook(
        current, site_name=f"Site {site.site_id}", ac_name=f"AC {ac_id} / original Task {task_id}",
        role="原任务历史观察", address="非 Current；原 AP IP 仅为观察属性",
    )
    book = load_workbook(BytesIO(payload))
    book.worksheets[0].title = "AP原任务历史观察"
    note = book["导出说明"]
    note.delete_rows(2, note.max_row)
    for label, value in (("范围", "原 Task 核证 AP 观察；非 Current"), ("局点 ID", str(site.site_id)),
                         ("原 AC ID", str(ac_id)), ("FIT_AP ID", str(fit_ap_id)),
                         ("原 Task ID", str(task_id)), ("原 Session ID", str(session_id)),
                         ("原回执摘要", receipt_sha256), ("原 Raw 摘要", first["raw_sha256"]),
                         ("观察数", len(rows))):
        note.append([label, value])
        for cell in note[note.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    output = BytesIO()
    book.save(output)
    book.close()
    if output.tell() > MAX_BYTES:
        raise ValueError("AP original Task export exceeds byte bound")
    if not site.active():
        raise PermissionError("AP History scope ended before export completed")
    return output.getvalue()
