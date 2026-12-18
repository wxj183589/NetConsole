"""B10 opt-in Static foundation exchange. No production/default integration."""

from __future__ import annotations

import json
from dataclasses import dataclass

from netconsole.core.v2_basic_exchange import (
    FoundationEntity,
    FoundationReceipt,
    ManifestPreview,
    Scalar,
    foundation_manifest_sha256,
    preview_foundation_manifest,
)
from netconsole.core.v2_foundation_package import read_foundation_package
from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding, _num, _uuid
from netconsole.repositories.v2_shadow import Domain, Shadow


def _fields(entity: FoundationEntity) -> str:
    return json.dumps(
        dict(entity.fields), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _entity(key, row):
    if row is None:
        return None
    return FoundationEntity(
        key, row[0], tuple(sorted(json.loads(row[1]).items())), bool(row[2])
    )


def _current(db, key: DeviceKey):
    return _entity(
        key,
        db.execute(
            "SELECT owner,fields,retired FROM foundation_current WHERE device=?",
            (key.device_id,),
        ).fetchone(),
    )


def _baseline(db, key: DeviceKey, issuer: str):
    return _entity(
        key,
        db.execute(
            "SELECT issuer,fields,retired FROM foundation_base WHERE issuer=? AND device=?",
            (issuer, key.device_id),
        ).fetchone(),
    )


@dataclass(frozen=True, slots=True)
class FoundationExchange:
    shadow: Shadow

    def __post_init__(self):
        if type(self.shadow) is not Shadow or self.shadow.foundation is not True:
            raise ValueError("opt-in Static foundation schema required")

    def _key(self, key: DeviceKey):
        if type(key) is not DeviceKey or key.site_id != self.shadow.site:
            raise ValueError("wrong foundation site")

    def current(self, key: DeviceKey) -> FoundationEntity | None:
        self._key(key)
        with self.shadow._db(Domain.STATIC) as db:
            return _current(db, key)

    def attested_display_fields(
        self, binding: LocalDeviceBinding, *, include_location: bool
    ) -> dict[str, Scalar] | None:
        """Read exactly the requested display fields in one authority snapshot."""
        if type(binding) is not LocalDeviceBinding:
            raise ValueError("typed foundation binding required")
        self._key(binding.device)
        with self.shadow._db(Domain.STATIC) as db:
            row = db.execute(
                "SELECT f.owner,f.fields,f.retired,p.fields,p.retired FROM binding b "
                "JOIN foundation_current f ON f.device=b.device AND f.owner=b.authority "
                "JOIN foundation_base p ON p.issuer=b.authority AND p.device=b.device "
                "WHERE b.authority=? AND b.incarnation=? AND b.domain=? AND b.local_id=? "
                "AND b.device=?",
                (binding.authority_id, binding.incarnation_id, binding.domain,
                 binding.local_id, binding.device.device_id),
            ).fetchone()
            if row is None or row[2] != 0 or row[4] != 0:
                return None
            current = _entity(binding.device, row[:3])
            published = _entity(binding.device, (row[0], row[3], row[4]))
            local, baseline = dict(current.fields), dict(published.fields)
            fields = ("name", "location") if include_location else ("name",)
            for field in fields:
                if field not in local or field not in baseline:
                    return None
                if (
                    type(local[field]) is not type(baseline[field])
                    or local[field] != baseline[field]
                ):
                    return None
            return {field: local[field] for field in fields}

    def baseline(self, key: DeviceKey, issuer: str) -> FoundationEntity | None:
        self._key(key)
        _uuid(issuer)
        with self.shadow._db(Domain.STATIC) as db:
            return _baseline(db, key, issuer)

    def receipt(self, issuer: str, revision: int) -> tuple[str, str] | None:
        _uuid(issuer)
        _num(revision)
        with self.shadow._db(Domain.STATIC) as db:
            return db.execute(
                "SELECT manifest_sha,wire_sha FROM foundation_receipt WHERE issuer=? AND revision=?",
                (issuer, revision),
            ).fetchone()

    def history_event(self, key: DeviceKey, issuer: str, revision: int):
        self._key(key)
        _uuid(issuer)
        _num(revision)
        with self.shadow._db(Domain.STATIC) as db:
            return db.execute(
                "SELECT action,base_fields,current_fields,retired FROM foundation_event "
                "WHERE issuer=? AND revision=? AND device=?",
                (issuer, revision, key.device_id),
            ).fetchone()

    def patch_local(
        self,
        key: DeviceKey,
        *,
        local_authority: str,
        expected: FoundationEntity | None,
        fields: tuple[tuple[str, Scalar], ...],
    ) -> FoundationEntity:
        """Record explicit local discovery or a CAS local patch without changing ownership."""
        self._key(key)
        edit = FoundationEntity(key, local_authority, fields)
        if expected is not None and (
            type(expected) is not FoundationEntity or expected.key != key
        ):
            raise ValueError("invalid expected local state")
        with self.shadow._db(Domain.STATIC, write=True) as db:
            current = _current(db, key)
            if (current is None) != (expected is None) or (
                current is not None
                and expected is not None
                and (current.owner_id, current.retired, _fields(current))
                != (expected.owner_id, expected.retired, _fields(expected))
            ):
                raise ValueError("stale local foundation state")
            if current is not None and current.retired:
                raise ValueError("retired foundation cannot be locally resurrected")
            if current is None:
                db.execute(
                    "INSERT INTO foundation_current VALUES(?,?,?,0)",
                    (key.device_id, local_authority, _fields(edit)),
                )
                return edit
            data = dict(current.fields)
            data.update(edit.fields)
            merged = FoundationEntity(
                key, current.owner_id, tuple(sorted(data.items()))
            )
            db.execute(
                "UPDATE foundation_current SET fields=? WHERE device=?",
                (_fields(merged), key.device_id),
            )
            return merged

    def apply(
        self, raw: bytes, *, expected_wire_sha256: str, expected_issuer: str
    ) -> ManifestPreview:
        """Validate externally pinned bytes, reconcile all changes, commit one Static transaction."""
        site = self.shadow.site
        m = read_foundation_package(
            raw,
            expected_wire_sha256=expected_wire_sha256,
            site_id=site,
            issuer_id=expected_issuer,
        )
        pin = foundation_manifest_sha256(m)
        with self.shadow._db(Domain.STATIC, write=True) as db:
            previous = db.execute(
                "SELECT manifest_sha,wire_sha FROM foundation_receipt WHERE issuer=? AND revision=?",
                (m.issuer_id, m.new_revision),
            ).fetchone()
            if previous is not None:
                if previous != (pin, expected_wire_sha256):
                    raise ValueError("same foundation revision, different content")
                return ManifestPreview((), True, None)
            last = db.execute(
                "SELECT revision,manifest_sha FROM foundation_receipt WHERE issuer=? ORDER BY revision DESC LIMIT 1",
                (m.issuer_id,),
            ).fetchone()
            latest = (
                FoundationReceipt(site, m.issuer_id, *last)
                if last is not None
                else None
            )
            accepted = latest.revision if latest is not None else 0
            baseline = {c.key: _baseline(db, c.key, m.issuer_id) for c in m.changes}
            current = {c.key: _current(db, c.key) for c in m.changes}
            plan = preview_foundation_manifest(
                m,
                expected_site=site,
                expected_authority=expected_issuer,
                expected_sha256=pin,
                accepted_revision=accepted,
                latest_receipt=latest,
                baseline=baseline,
                current=current,
            )
            if plan.candidate_receipt is None:
                return (
                    plan  # All entities are held; no receipt or field writes occurred.
                )
            db.execute(
                "INSERT INTO foundation_receipt VALUES(?,?,?,?)",
                (m.issuer_id, m.new_revision, pin, expected_wire_sha256),
            )
            for change, (_, decision) in zip(m.changes, plan.results, strict=True):
                if change.authoritative is None and not change.tombstone:
                    continue
                prior = baseline[change.key]
                base_fields = dict(prior.fields) if prior is not None else {}
                if change.authoritative is not None:
                    base_fields.update(change.authoritative.fields)
                new_base = FoundationEntity(
                    change.key,
                    m.issuer_id,
                    tuple(sorted(base_fields.items())),
                    change.tombstone,
                )
                result = decision.result
                if (
                    result is None
                    or result.owner_id != m.issuer_id
                    or result.retired != change.tombstone
                ):
                    raise ValueError(
                        "reconciled foundation state lacks ownership or retirement evidence"
                    )
                db.execute(
                    "INSERT INTO foundation_base VALUES(?,?,?,?) ON CONFLICT(issuer,device) "
                    "DO UPDATE SET fields=excluded.fields,retired=excluded.retired",
                    (
                        m.issuer_id,
                        change.key.device_id,
                        _fields(new_base),
                        int(new_base.retired),
                    ),
                )
                db.execute(
                    "INSERT INTO foundation_current VALUES(?,?,?,?) ON CONFLICT(device) "
                    "DO UPDATE SET fields=excluded.fields,retired=excluded.retired",
                    (
                        change.key.device_id,
                        m.issuer_id,
                        _fields(result),
                        int(result.retired),
                    ),
                )
                db.execute(
                    "INSERT INTO foundation_event VALUES(?,?,?,?,?,?,?)",
                    (
                        m.issuer_id,
                        m.new_revision,
                        change.key.device_id,
                        "tombstone" if change.tombstone else "upsert",
                        _fields(new_base),
                        _fields(result),
                        int(result.retired),
                    ),
                )
            return plan
