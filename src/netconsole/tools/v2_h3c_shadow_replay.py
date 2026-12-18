"""Connect TEST-only durable H3C text, the batch intent and shadow SQLite."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from netconsole.core.v2_identity_contract import BatchKey, ObservationEnvelope, _hash, _uuid
from netconsole.parsers.h3c.interface_parser import parse_interface_brief
from netconsole.parsers.h3c.lldp_parser import parse_lldp_neighbors
from netconsole.parsers.h3c.transceiver_parser import parse_transceiver_diagnosis
from netconsole.repositories.v2_shadow import FactKind, Shadow
from netconsole.services.v2_raw_response_store import DurableResponse, TestRawResponseStore
from netconsole.storage.v2_batch_journal import BatchPlan, BatchState, Projection, Step, TestBatchJournal

_PARSER = "shadow.h3c-pilot.v1"
_PARSERS = {
    "interfaces": (FactKind.STATE, parse_interface_brief),
    "optical": (FactKind.OPTICAL, parse_transceiver_diagnosis),
    "lldp": (FactKind.LLDP, parse_lldp_neighbors),
}


@dataclass(frozen=True, slots=True)
class _Fact:
    envelope: ObservationEnvelope
    kind: FactKind
    subject: str
    row_count: int
    selector: str

    def payload(self) -> dict:
        return {"row_count": self.row_count, "selector": self.selector}


def _wire(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def _sha(b: bytes) -> str:
    return sha256(b).hexdigest()


def _evidence(response: DurableResponse) -> dict:
    o = response.observation
    return {
        "stream": asdict(o.key.stream), "sequence": o.key.sequence, "raw": asdict(o.raw),
        "capture_format": o.capture_format.value, "source_profile": o.source_profile,
        "role": o.role.value, "metadata_sha256": o.metadata_sha256, "selector": response.selector,
    }


def _read(store: TestRawResponseStore, batch: BatchKey) -> list[DurableResponse]:
    if batch.stream != store.stream or batch.last_sequence - batch.first_sequence >= len(_PARSERS):
        raise ValueError("wrong stream or TEST slice exceeds three responses")
    results = []
    for sequence in range(batch.first_sequence, batch.last_sequence + 1):
        response = store.read(sequence)
        if type(response) is not DurableResponse:
            raise ValueError("requested response is not durably recorded")
        results.append(response)
    return results


def manifest_sha256(responses: list[DurableResponse]) -> str:
    """The sender/fixture may pin this before the receiver opens its stores."""
    return _sha(b"netconsole:v2:h3c-shadow-manifest:v1\0" + _wire([_evidence(r) for r in responses]))


def _verify_history(shadow: Shadow, facts: list[_Fact]) -> None:
    for f in facts:
        o = f.envelope
        expect = (o.raw.sha256, o.raw.byte_length, o.capture_format.value,
                  o.source_profile, o.role.value, o.metadata_sha256)
        if shadow.locate(o.key) != expect or shadow.find_fact(o.key, f.kind, f.subject, _PARSER) != f.payload():
            raise ValueError("confirmed shadow history does not match the journal")


def _verify_dynamic(shadow: Shadow, facts: list[_Fact]) -> None:
    for f in facts:
        key = f.envelope.key
        now = shadow.current(key, f.kind, f.subject, _PARSER)
        if now is None or now[0] < key.sequence or (now[0] == key.sequence and json.loads(now[1]) != f.payload()):
            raise ValueError("confirmed shadow current projection does not match the journal")


def replay_h3c_shadow(
    store: TestRawResponseStore,
    shadow: Shadow,
    journal: TestBatchJournal,
    batch: BatchKey,
    *,
    subject: str,
    expected_manifest_sha256: str,
) -> BatchState:
    """Cold replay an externally pinned bounded H3C response slice.

    Separate DB transactions; use finalized journal status as the only success
    signal. The shadow is private TEST output and not general-purpose read API.
    """
    _uuid(subject)
    _hash(expected_manifest_sha256)
    if batch.stream.site_id != shadow.site or batch.stream.site_id != journal.site_id:
        raise ValueError("independent endpoints do not agree on the site")
    received = _read(store, batch)
    if manifest_sha256(received) != expected_manifest_sha256:
        raise ValueError("independent raw manifest mismatch")
    facts = []
    for r in received:
        if r.selector not in _PARSERS:
            raise ValueError("unrecognized H3C response selector")
        kind, parser = _PARSERS[r.selector]
        facts.append(_Fact(r.observation, kind, subject, len(parser(r.response_text)), r.selector))
    summary = _wire({
        "subject": subject, "parser": _PARSER,
        "manifest_sha256": expected_manifest_sha256,
        "facts": [[f.envelope.key.sequence, f.kind.value, f.payload()] for f in facts],
    })
    payloads = [(s, s.value.encode("ascii") + b"\0" + summary) for s in (Step.HISTORY, Step.DYNAMIC, Step.TASKS)]
    plan = BatchPlan(batch, expected_manifest_sha256, tuple(Projection(step, _sha(data)) for step, data in payloads))
    state = journal.begin(plan)
    if Step.HISTORY not in state.completed_steps:
        shadow.record_many(f.envelope for f in facts)
        for f in facts:
            shadow.fact(f.envelope.key, f.kind, f.subject, _PARSER, f.payload())
        state = journal.apply(plan, *payloads[0])
    _verify_history(shadow, facts)

    if Step.DYNAMIC not in state.completed_steps:
        shadow.rebuild_current()
        state = journal.apply(plan, *payloads[1])
    _verify_dynamic(shadow, facts)

    if Step.TASKS not in state.completed_steps:
        for stage in ("received", "persisted", "parsed", "projected"):
            shadow.receipt(batch, stage, expected_manifest_sha256)
        journal.apply(plan, *payloads[2])
    for stage in ("received", "persisted", "parsed", "projected"):
        if shadow.receipt(batch, stage) != (expected_manifest_sha256,):
            raise ValueError("confirmed shadow task receipt does not match the journal")
    return journal.finalize(plan)
